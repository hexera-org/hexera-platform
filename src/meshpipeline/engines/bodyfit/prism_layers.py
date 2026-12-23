# Responsibility: Grow the prism layer stack on a closed wall triangulation ourselves (route P): a direction per wall node visible from every face around it, a height per node from the collision and gap rules, a real stair-step where a node has no such direction or no room, every prism checked as it is built; and hand the tet filler the closed triangle surface it must start from.
# Owns: the layer columns, the prisms, the layered/bare split of the wall, the filler surface (layer top + step sides as triangle pairs + bare wall), and the stitching of prisms and filler cells into one polyMesh.
# Boundaries: pure numpy (vtk only for the gap rays); no mesher runs here. Millimetres in, as the mesh script works; the polyMesh is written in metres.
# Collaborates with: engines/bodyfit/bodyfit_mesh.py (route P: build, fill with gmsh, stitch), the hex-core band (which starts from the same filler surface: `LayerStack.filler_surface`).
"""ROUTE P: OUR OWN PRISM LAYERS (LAD-cfd-19).

1. DIRECTION. Each wall node grows its stack along the area-weighted normal turned until it points out of every
   face around it by at least VISIBLE_COS (the visibility cone). A node with no such direction (a knife edge
   sharper than the cone allows) gets no layers. Away from sharp edges the direction is smoothed over a few rings, and
   round an edge, a corner or a tight curve the turn is spread along the wall over the stack's own height
   (spread_directions), so the stack stands there whatever the size of the wall's cells.
2. HEIGHT. One stack (first height, growth, count) scaled per node: cut where two nodes' directions converge (a
   concave corner, at CONVERGE_SHARE of where the tops would meet), where a ray along the direction meets the wall
   again (a gap, a fin root: GAP_SHARE of the gap, and - LAD-cfd-26, THE SLOT - no more than leaves the filler a core
   of SLOT_CORE x the wall edge between the two tops, never under SLOT_FLOOR of the gap - a thin stack, not a bare
   wall; the floor of a grounded body counts as a wall with no stack), and where a layer-top triangle would fold; then no node more
   than NEIGHBOUR_RATIO times its layered neighbour's height. A node under MIN_SCALE gets no layers.
   THE FIRST LAYER ASKED IS THE ONE BUILT WHEREVER THE STACK HAS ROOM: a lowered column keeps it and grows more slowly
   (profile_table); only a column with less room than its count of first layers has them thinner.
   Then two shape rules: the top layer no taller than the first cell the filler makes on it (FLAT_TOP of the width of
   the wall there: the layers stop growing at that height, and never go under the first one for it), and every
   layer-top triangle within TOP_SHAPE_AREA of its wall triangle's area with its smallest angle at least
   TOP_SHAPE_ANGLE of the wall triangle's (a lower height rather than a bare wall, TOP_SHAPE_CUT a pass).
3. TAPER AND COLLAPSE. A wall triangle carries layer cells when any of its nodes has a stack; a node with none is a
   collapsed column (every level is the wall node itself), so the triangle's cells are pyramids or tetrahedra that
   fan down to it, and the layer top comes down to the wall without a cliff (STEP_FOOT keeps that slope gentle).
   Such a triangle's levels are one cell, wall to top: a fan cell a level high is flat.
   A stair-step - a wall triangle with no layer cells beside one with them - is left only where a cell could not be
   made sound by lowering its column. Each prism is
   checked as it is built (positive volume on all six corner tetrahedra, its top facing as its base, its top's area
   in a sane band); a triangle with a failing prism becomes bare and the check runs again.
4. THE FILLER SURFACE (`LayerStack.filler_surface`): the layer top over the layered triangles, the step's side quads
   each split into two triangles on the same diagonal the prism uses, and the bare wall - one closed triangle
   surface, facing into the fluid, for a triangle-only filler (gmsh HXT) or the hex-core band.
5. THE STEP IN BANDS. On the step's side the thin low levels would hand the filler needle triangles (a level's
   height against a wall edge's length) and the filler's cells there would be slivers. So the levels are grouped into
   bands (`step_bands`: from the wall up, a band closes once it is STEP_BAND_SHARE of the step's typical edge long),
   the step's side is two triangles per band, and on a triangle at the step each band's prisms are one cell (a
   polyhedron: per-level faces towards its layered neighbours, two triangles towards the filler). The column's points
   inside a band sit on the band's edges as hanging points, in every face that uses that edge.
6. STITCH (`write_polymesh`): prisms (a stepped prism's side is its two triangles: a polyhedron to OpenFOAM), the
   banded step cells and the filler's cells matched face by face into one polyMesh.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from meshpipeline.engines.bodyfit.crossings import Crossings, crossing_triangles
from meshpipeline.engines.bodyfit.edge_sizing import TRI_AREA
from meshpipeline.engines.bodyfit.hexcore import FIRST_CELL_PER_SIZE
from meshpipeline.engines.bodyfit.wall_net import WallNet, ends_at, net_of, spans
from meshpipeline.engines.in_order import Rows, in_order, row_order
from meshpipeline.engines.vec3 import cross, dot, length, unit

RULE = "LAD-cfd-19"
RULE_SLOT = "LAD-cfd-26"
#: THE STACK MEETS ANOTHER BOUNDARY PLANE (build's `meets`; MEET_THROUGH_SHARE's note below)
RULE_MEET = "ENG-15"
VISIBLE_COS = 0.42          # about 65 degrees off a face's normal at most (a column leaning further makes the faces
                            # between its levels too far out of square: lab, 30 Nov, rocket)
SMOOTH_COS = 0.94           # a node whose faces are all within about 20 degrees of each other is smoothed
SMOOTH_PASSES = 3
CONVERGE_SHARE = 0.4
GAP_SHARE = 0.45
NEIGHBOUR_RATIO = 1.5
MIN_SCALE = 0.05
TOP_AREA_BAND = (0.2, 5.0)
TOP_FACING_COS = 0.3
MAX_REPAIRS = 12
UNTANGLE_PASSES = 12
UNTANGLE_CUT = 0.6
STEP_BAND_SHARE = 0.6       # a step band is at least this share of the step's median edge long
#: the top layer's height at most this share of the width (square root of the area) of the wall under it: the height of
#: the first cell the filler makes on it (hexcore.FIRST_CELL_PER_SIZE of the wall cell's edge), so the step from the last
#: layer to the first cell outside is smooth both ways. It was 0.45, 0.30 of an edge, while the plan ends its stack at
#: 0.40 of the wall cell (plan.LAST_LAYER_REL): every column of every wall was lowered, and all its layers with it
FLAT_TOP = FIRST_CELL_PER_SIZE / TRI_AREA ** 0.5
STEP_BACK_FLAT = 0.45       # ...and the lower share a column steps back to where a face between its cells is out of square
TOP_SHAPE_AREA = (0.5, 2.0)
TOP_SHAPE_ANGLE = 0.4
TOP_SHAPE_CUT = 0.75
TOP_SHAPE_PASSES = 10
STEP_FOOT = 0.15           # a layered node beside a node with no layers: at most this share of the stack (a taper)
PRISM_CUT = 0.75            # a failing prism lowers its column by this before its triangle is made bare
CELL_ANGLE_MAX = 60.0       # degrees: a face between two layer cells this far out of square lowers its columns
CELL_ANGLE_PASSES = 10
CELL_SKEW_MAX = 3.0         # checkMesh calls a face past 4 highly skewed
CELL_ANGLE_OVER_FLAT = 5.0  # degrees the stack's height may add to a face's angle before its columns are lowered
#: the level faces (between two levels of one column) checked too: where a triangle's columns lean far and fan out (a
#: convex edge) its level faces tilt more the higher they stand, so a lower column does square them (00068032: 480
#: prism-prism faces past 70, mid-stack on triangles at a convex edge, columns 55-57 deg off the wall and 17-19 deg
#: apart; checked past 68 deg: 560 -> 35 faces past 70, full stack 81.3 -> 78.1%; past 60: 26 but 74.1%; lab 1 Dec)
LEVEL_ANGLE_MAX = 68.0      # degrees: a level face past this (and past its flat angle + CELL_ANGLE_OVER_FLAT)
#: the layer top's slope against the wall at most between two nodes; None = no such limit. OFF: at 0.36 (about 20
#: degrees) the board's rotor went 421 -> 134 faces past 70, but the tail plane (0 -> 3) and the car (0 -> 3) lost
#: their clean meshes and the pick then took route B with far less layer cover (board bfP_3/bfQ_3, 30 Nov)
SLOPE_MAX: float | None = None
#: a triangle with a collapsed corner (a node with no layers) is ONE cell from the wall to its top, not a cell per
#: level: per level its cells are pyramids and tetrahedra a level high and a wall edge long whose faces towards the
#: levels above and below lie almost flat on each other - Fluent's orthogonal quality there is about the level's
#: height over the edge (0.006 at the knife edges of 00045950, the board's worst cell; 400 of its cells under 0.1).
#: One cell over the whole taper has the wall triangle and the top as its faces and stands as high as the taper.
#: LAD-cfd-26, A SLOT (a ray from the node meets the wall again): the filler's core between the two layer tops at least
#: this share of the wall edge there - at GAP_SHARE alone a slot about a cell wide kept a tenth of itself for the
#: filler and its tets were flat (00052596: 14,664 of its 14,829 faces past 70; lab 30 Nov). None = GAP_SHARE only.
SLOT_CORE: float | None = 0.5
SLOT_FLOOR = 0.2            # the stack keeps at least this share of a slot too thin for the full core
#: a switch, OFF: a slot narrower than this share of the wall edge gets no layers, the stack tapering to it. Measured
#: worse than the thin stack: taking the stack off a spot puts crowded taper cells and fill tets on the raw wall beside
#: it (a 0.3 mm slot in 1 mm cells: 24-34 faces past 70 bare, 0 with a 0.1-of-the-gap stack; 00026497 any-layer cover
#: 98.9 -> 95.6%; lab 30 Nov). None = never bare: a thin stack is the rule.
SLOT_BARE: float | None = None
#: LAD-cfd-tmp84, A SHARP EDGE'S LAYERS END BEFORE THE EDGE: where the two walls of an edge meet at a sharp angle (a
#: knife edge the stack wraps round, or a narrow groove the two walls' stacks meet in) the side face between the two
#: walls' layer cells over the edge is skewed by the angle alone - squashed flat it is as skewed, so no lowering
#: squares it (checkMesh, clean bench 6 Dec: a 67-degree groove 12,757 faces up to 6.25; a knife edge about 55
#: degrees 427 faces up to 4.95; 90-degree corners stay under 4). Such an edge's nodes get no layers: the stack tapers
#: down to the edge (STEP_FOOT) and the filler meets the edge, as at a floor contact. Recorded and said with the mesh.
RULE_SHARP_EDGE = "LAD-cfd-tmp84"
SHARP_EDGE_SKEW = 4.0          # the builder's own skewness of a side face over the edge, real and squashed flat
SHARP_EDGE_FLAT_SLACK = 0.5    # ...squashed flat at least SHARP_EDGE_SKEW less this: the angle does it, not the height
SHARP_EDGE_PLACES = 5
SMOOTH_HEIGHT_PASSES = 8  # peaks lowered: no layered node over (1 + SMOOTH_HEIGHT_SLACK) of its neighbours' mean
SMOOTH_HEIGHT_SLACK = 0.15


@dataclass
class LayerStack:
    """The built stack on one closed wall (millimetres)."""
    V: np.ndarray                 # (nv, 3) wall nodes
    T: np.ndarray                 # (nt, 3) wall triangles, facing into the fluid
    D: np.ndarray                 # (nv, 3) growth direction per node, as long as a column leans (upright_length): a
                                  # height h along it stands h off the wall
    s: np.ndarray                 # (nv,) height scale per node, 0 = no layers
    H: np.ndarray                 # (n + 1,) the stack's level heights, H[0] = 0
    layered: np.ndarray           # (nt,) bool: the triangle carries prisms
    record: dict = field(default_factory=dict)
    bands: np.ndarray | None = None   # level boundaries of the step's bands (0 ... n); None = every level
    #: THE STACK MEETS A PLANE (build's `meets`): per meet {"nodes", "normal", "origin", "loops" (wall-node loops
    #: along the wall's open rim on that plane)}; None = no meet
    meets: list | None = None
    #: CFDREQ-904: the kept-first level heights per scale (profile_table); None = every height scaled by s
    table: np.ndarray | None = None
    #: LAD-cfd-tmp25, LAYERS COUNTED PER SPOT: a column holds the whole asked layers that fit under its scale (each at
    #: its asked height), its levels above them at its top (stepped_heights); False: every height scaled by s
    stepped: bool = False
    #: CFDREQ-64, LAYERS ON CHOSEN FACES: (nv, 2) per node its group's own first layer (mm) and growth - a column of
    #: count c holds the group's own first c layers (own_heights), so a column lowered by a count at a border keeps the
    #: same levels as its full neighbours (the step cells sit square on them); first 0 = the stack as above
    own: np.ndarray | None = None
    #: CFDREQ-64 amended: the wall edges the neighbour rules (_ratio_limit) run on when the stack tapers to bare faces
    #: by the angle (build's `taper_to`: those faces' edges left out, so STEP_FOOT never ramps the stack there); None =
    #: every wall edge
    ratio_edges: np.ndarray | None = None
    #: THE ENGINEER'S FEWER LAYERS AT A PLACE (cut_to, 22 Dec): (nv,) the most layers each column holds - the first of its
    #: own, each as high as it was, its levels above them at its top. The other columns are not touched: `stepped` is the
    #: whole wall's way, and asking it for one place made 5 layers 2 everywhere (b001_015, b003_003). None = no limit
    cut: np.ndarray | None = None
    #: THE LAYERS LIE ON A CURVED OPENING, NOT ON A CHORD OF IT (lid_surface.Lid.bend): (nv, 2, 3) what a level's point
    #: moves per its height and per its height squared, zero but on such an opening's rim; None = every column straight
    bend: np.ndarray | None = None

    @property
    def varied(self) -> bool:
        """Whether a column may hold fewer levels than the stack (its levels over its count at its top)."""
        return self.stepped or self.cut is not None

    def heights(self, nodes) -> np.ndarray:
        """(len(nodes), n + 1) the level heights of these nodes' columns (mm)."""
        s = self.s[np.asarray(nodes, dtype=np.int64)]
        out = stepped_heights(self.H, s) if self.stepped else scaled_heights(self.H, s, self.table)
        if self.own is not None:
            out = own_heights(self.H, self.s[np.asarray(nodes, dtype=np.int64)], out,
                              self.own[np.asarray(nodes, dtype=np.int64)], self.stepped)
        if self.cut is not None:
            most = np.minimum(self.cut[np.asarray(nodes, dtype=np.int64)], self.n)
            out = np.minimum(out, np.take_along_axis(out, np.atleast_1d(most)[:, None], axis=1))
        return out

    def counts(self) -> np.ndarray:
        """(nv,) the layers each node's column holds: 0 with no column; stepped, the whole asked layers under its scale
        (at least 1); else the whole stack - and never more than its own limit (`cut`)."""
        k = stepped_count(self.H, self.s) if self.stepped else np.where(self.s > 0, self.n, 0).astype(np.int64)
        return k if self.cut is None else np.minimum(k, self.cut)

    def prism_live(self) -> np.ndarray:
        """(n * m,) per prism of `prisms()`: whether it is a cell - a stepped column's levels above every corner's count
        are no prism (all three corners at their tops)."""
        m = int(self.layered.sum())
        if not self.varied:
            return np.ones(self.n * m, bool)
        k = self.counts()[self.T[self.layered]].max(axis=1)
        return (np.arange(self.n)[:, None] < k[None, :]).reshape(-1)

    def meet_rings(self) -> list[list[np.ndarray]]:
        """Per meet, its rim loops as the TOP points' ids (`points()`): the ring the stack's top leaves in the plane - a
        collapsed column's top is the wall node itself. What is inside the rings is the boundary's own to close."""
        if not self.meets:
            return []
        ids = self.column_ids()
        return [[ids[np.asarray(lp, np.int64), self.n] for lp in m["loops"]] for m in self.meets]

    def meet_points(self) -> list[np.ndarray]:
        """Per meet, every point id of its rim nodes' columns (wall node and levels): the corners of the prism sides
        that lie in the plane (their faces are the plane's boundary, not the wall's)."""
        if not self.meets:
            return []
        ids = self.column_ids()
        return [np.unique(ids[np.asarray(m["nodes"], np.int64)].ravel()) for m in self.meets]

    def band_levels(self) -> np.ndarray:
        return np.arange(self.n + 1) if self.bands is None else np.asarray(self.bands, dtype=np.int64)

    @property
    def n(self) -> int:
        return len(self.H) - 1

    def live_nodes(self) -> np.ndarray:
        """The nodes with a column of their own: in a layered triangle, with a stack."""
        on = np.zeros(len(self.V), bool)
        on[self.T[self.layered]] = True
        return np.flatnonzero(on & (self.s > 0))

    def column_ids(self) -> np.ndarray:
        """(nv, n + 1) point id of each node's level; level 0 is the wall node itself, and every level of a node with
        no column of its own (a collapsed column) is the wall node too."""
        nv, n = len(self.V), self.n
        ids = np.repeat(np.arange(nv, dtype=np.int64)[:, None], n + 1, axis=1)
        nodes = self.live_nodes()
        cnt = self.counts()[nodes] if self.varied else None
        k = nv
        for lev in range(1, n + 1):
            if cnt is None:
                ids[nodes, lev] = np.arange(k, k + len(nodes))
                k += len(nodes)
                continue
            # LAD-cfd-tmp25: a stepped column's levels above its count are its top point
            up = nodes[cnt >= lev]
            ids[up, lev] = np.arange(k, k + len(up))
            k += len(up)
            rest = nodes[cnt < lev]
            ids[rest, lev] = ids[rest, lev - 1]
        return ids

    def points(self, ids: np.ndarray | None = None) -> np.ndarray:
        """Every point of the stack: the wall nodes, then each layered node's levels 1..n (`ids`: column_ids)."""
        ids = self.column_ids() if ids is None else ids
        P = np.zeros((int(ids.max()) + 1, 3))
        P[: len(self.V)] = self.V
        nodes = self.live_nodes() if self.n else np.zeros(0, dtype=np.int64)
        Hn = self.heights(nodes)
        for lev in range(1, self.n + 1):
            P[ids[nodes, lev]] = self.at(nodes, Hn[:, lev])
        return P

    def at(self, nodes, h) -> np.ndarray:
        """The points of these nodes' columns at the heights h (one per node)."""
        P = self.V[nodes] + self.D[nodes] * h[:, None]
        if self.bend is not None:
            b = self.bend[nodes]
            P += b[:, 0] * h[:, None] + b[:, 1] * (h ** 2)[:, None]
        return P

    def columns(self, nodes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """((n + 1, len(nodes), 3) the points of these nodes' columns, level by level, (len(nodes), n) whether the level
        above each stands off it) - of nodes that are in a layered triangle."""
        up = self.heights(nodes)
        live = self.s[nodes] > 0
        P = np.empty((self.n + 1, len(nodes), 3))
        P[0] = self.V[nodes]
        for lev in range(1, self.n + 1):
            P[lev] = self.at(nodes, np.where(live, up[:, lev], 0.0))
        own = np.arange(self.n)[None, :] < self.counts()[nodes][:, None] if self.varied else np.ones((1, self.n), bool)
        return P, own & live[:, None]

    def border_edges(self) -> np.ndarray:
        """(m, 2) directed edges (a, b) of layered triangles, in their winding, whose other triangle is bare."""
        t1, t2, e1, e2 = net_of(self.T, len(self.V)).pairs
        L1, L2 = self.layered[t1], self.layered[t2]
        first = L1 & ~L2
        return np.where(first[:, None], e1, e2)[first | (L2 & ~L1)].astype(np.int64).reshape(-1, 2)

    def _border_per_side(self, border: np.ndarray) -> np.ndarray:
        """(m, 3) bool per layered triangle: its edge (a,b), (b,c), (c,a), as wound, is one of the `border` edges."""
        t = self.T[self.layered]
        nv = np.int64(max(len(self.V), int(self.T.max()) + 1 if len(self.T) else 1))
        bk = np.unique(border[:, 0].astype(np.int64) * nv + border[:, 1])
        out = np.zeros((len(t), 3), bool)
        for j, (x, y) in enumerate(((0, 1), (1, 2), (2, 0))):
            out[:, j] = np.isin(t[:, x].astype(np.int64) * nv + t[:, y], bk)
        return out

    def _owner_of_directed(self, edges: np.ndarray) -> np.ndarray:
        """The layered triangle wound along each directed edge (a, b) (the last such triangle, where two are)."""
        tl = np.where(self.layered)[0]
        t = self.T[tl]
        nv = np.int64(max(len(self.V), int(self.T.max()) + 1 if len(self.T) else 1))
        key = np.concatenate([t[:, 0] * nv + t[:, 1], t[:, 1] * nv + t[:, 2], t[:, 2] * nv + t[:, 0]]).astype(np.int64)
        who = np.concatenate([tl, tl, tl])
        o = np.lexsort((who, key))
        key, who = key[o], who[o]
        last = np.ones(len(key), bool)
        last[:-1] = key[1:] != key[:-1]
        key, who = key[last], who[last]
        q = edges[:, 0].astype(np.int64) * nv + edges[:, 1]
        pos = np.searchsorted(key, q)
        if len(q) and (pos.max() >= len(key) or not np.array_equal(key[pos], q)):
            raise KeyError("a border edge with no layered triangle wound along it")
        return who[pos]

    def filler_surface(self) -> tuple[np.ndarray, np.ndarray]:
        """THE SEAM: (points, triangles) of the closed surface the volume filler starts from, facing into the fluid -
        the layer top over the layered triangles (down to the wall at collapsed columns), each step side quad as two
        triangles on the prism's own diagonal, and the bare wall. Points are the stack's own (`points()`), so a
        filler that keeps them stitches exactly."""
        P, tri, _own = self.filler_surface_owned()
        return P, tri

    def filler_surface_owned(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """`filler_surface` and, per triangle, the wall triangle it stands on."""
        ids = self.column_ids()
        P = self.points(ids)
        n = self.n
        tl = np.where(self.layered)[0]
        tops = ids[self.T[tl]][:, :, n] if n else self.T[tl]
        bt = np.where(~self.layered)[0]
        lv = self.band_levels()
        be = self.border_edges()
        # per border edge, per band: (a0, b0, b1) and (a0, b1, a1); a collapsed column's side is no triangle
        sides = _band_sides(ids, be[:, 0], be[:, 1], lv)
        owners = np.repeat(self._owner_of_directed(be), 2 * (len(lv) - 1))
        ok = _three_distinct(sides)
        tri = np.vstack([tops, sides[ok], self.T[bt]])
        own = np.concatenate([tl, owners[ok], bt])
        return P, tri, own

    def split_sides(self) -> np.ndarray:
        """(m, 3) bool per prism of `prisms()`: its side on edge (a,b), (b,c), (c,a) faces a bare triangle - a step
        side, written as two triangles on the diagonal the filler surface uses."""
        return np.tile(self._border_per_side(self.border_edges()), (self.n, 1))

    def step_cells(self) -> dict:
        """The stack's cells for the stitch, with the step in bands: {prisms (m,6) per level as `prisms()`, cell_of (m,)
        the cell each prism belongs to (a band of a step triangle is one cell), skip (m,3) prism sides written by the
        band instead, extra (k,3) the band's step triangles, extra_cell (k,), hanging {(u, v): [points between]}}."""
        ids = self.column_ids()
        pr = self.prisms()
        t = self.T[self.layered]
        m = len(t)
        n = self.n
        lv = self.band_levels()
        be = self.border_edges()
        per = self._border_per_side(be)
        at_step = per.any(axis=1)
        cell = np.arange(n * m, dtype=np.int64)
        band_of = np.searchsorted(lv, np.arange(n), side="right") - 1
        for k in range(n):
            g = lv[band_of[k]]
            cell[k * m + np.where(at_step)[0]] = g * m + np.where(at_step)[0]
        # a triangle with a collapsed corner: its column is one cell, wall to top
        fan = np.where((self.s[t] <= 0).any(axis=1))[0]
        for k in range(n):
            cell[k * m + fan] = fan
        live = self.prism_live()
        if not live.all():
            # LAD-cfd-tmp25: a stepped triangle's levels over its corners' counts are no prism - each is numbered as
            # its highest prism's cell (so no cell is left empty) and written by none (`live`)
            top = self.counts()[t].max(axis=1) - 1
            for k in range(1, n):
                over = np.where(top < k)[0]
                cell[k * m + over] = cell[np.maximum(top[over], 0) * m + over]
        _, cell_of = np.unique(cell, return_inverse=True)
        skip = np.tile(per, (n, 1))
        # per step side (triangle by triangle, its edges in turn), per band: the band's two triangles
        jj, ee = np.where(per)
        x = t[jj, ee]
        y = t[jj, (ee + 1) % 3]
        extra = _band_sides(ids, x, y, lv)
        cells = cell_of[lv[:-1][None, :] * m + jj[:, None]] if len(lv) > 1 else np.zeros((len(jj), 0), np.int64)
        extra_cell = np.repeat(cells.reshape(-1), 2)
        ok = _three_distinct(extra)
        hanging: dict = {}
        nodes = np.unique(be.ravel()) if len(be) else np.zeros(0, np.int64)
        nodes = nodes[self.s[nodes] > 0]
        for g, g1 in zip(lv[:-1], lv[1:], strict=True):
            if g1 - g < 2:
                continue
            col = ids[nodes]
            for a0, a1, mid in zip(col[:, g].tolist(), col[:, g1].tolist(), col[:, g + 1:g1].tolist(), strict=True):
                if self.varied:
                    # a stepped column's top repeats over its count: the points strictly between, once each
                    if a0 == a1:
                        continue
                    mid = list(dict.fromkeys(x for x in mid if x != a0 and x != a1))
                    if not mid:
                        continue
                hanging[(a0, a1)] = mid
                hanging[(a1, a0)] = mid[::-1]
        return {"prisms": pr, "cell_of": cell_of.astype(np.int64), "skip": skip,
                "extra": extra[ok], "extra_cell": extra_cell[ok].astype(np.int64), "hanging": hanging,
                "live": None if live.all() else live}

    def prisms(self) -> np.ndarray:
        """(m, 6) prisms (a, b, c bottom; a', b', c' top) of every layered triangle and level."""
        ids = self.column_ids()
        out = []
        for k in range(self.n):
            t = self.T[self.layered]
            out.append(np.hstack([ids[t, k], ids[t, k + 1]]))
        return np.vstack(out) if out else np.zeros((0, 6), dtype=np.int64)


def _band_sides(ids: np.ndarray, a: np.ndarray, b: np.ndarray, lv: np.ndarray) -> np.ndarray:
    """(len(a) * bands * 2, 3) the two triangles (a0, b0, b1), (a0, b1, a1) of each edge (a, b)'s side in each band
    (levels lv[i] .. lv[i + 1]), edge by edge, band by band."""
    a = np.asarray(a, dtype=np.int64)
    b = np.asarray(b, dtype=np.int64)
    g, g1 = lv[:-1], lv[1:]
    a0, b0 = ids[a][:, g], ids[b][:, g]
    a1, b1 = ids[a][:, g1], ids[b][:, g1]
    f = np.stack([np.stack([a0, b0, b1], axis=-1), np.stack([a0, b1, a1], axis=-1)], axis=2)
    return f.reshape(-1, 3).astype(np.int64)


def _three_distinct(f: np.ndarray) -> np.ndarray:
    return (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])


def stack_heights(first: float, growth: float, n: int) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(float(first) * float(growth) ** np.arange(int(n)))])


#: CFDREQ-904, THE FIRST LAYER IS KEPT WHERE THE STACK IS LOWERED. A node whose stack must stand lower than the plan (a
#: concave corner, a gap, a top layer too tall for its wall) keeps the planned first layer and every layer: the growth
#: comes down until the stack fits, and only a stack lower than the layer count times the first layer is thinned evenly.
#: Scaling the whole column instead thinned the first cell with it: a fan asked for 1.2 mm got 0.36 mm in the middle of
#: its wall and 0.18 at a tenth of it (22 Dec), y+ about 6 where 20 was asked.
#: the scale grid the kept-first heights are tabled on (interpolated between)
_PROFILE_STEPS = 2048


def profile_table(H: np.ndarray) -> np.ndarray | None:
    """CFDREQ-904: (steps + 1, n + 1) level heights per stack scale s on np.linspace(0, 1, steps + 1) - the stack s x
    the planned height tall, its first layer the planned one and its growth lowered to fit; a stack under n first layers
    is n even layers. None: a stack with no growth to give (every height scaled by s is then the same thing)."""
    return _profile(tuple(np.asarray(H, dtype=float).tolist()))


@lru_cache(maxsize=64)
def _profile(levels: tuple[float, ...]) -> np.ndarray | None:
    H = np.asarray(levels, dtype=float)
    n = len(H) - 1
    if n < 2:
        return None
    first, total = float(H[1]), float(H[-1])
    if total <= n * first * (1.0 + 1e-9):
        return None
    S = np.linspace(0.0, 1.0, _PROFILE_STEPS + 1)
    tab = np.zeros((len(S), n + 1))
    lev = np.arange(n + 1, dtype=float)
    g_hi = float((H[2] - H[1]) / max(float(H[1]), 1e-300))
    for i, sv in enumerate(S):
        want = sv * total
        if want <= n * first:
            tab[i] = lev * (want / n)
            continue
        lo, hi = 1.0, max(g_hi, 1.0 + 1e-12)
        for _ in range(60):                       # the growth whose n layers from `first` make `want`
            g = 0.5 * (lo + hi)
            tot = first * n if g - 1.0 < 1e-12 else first * (g ** n - 1.0) / (g - 1.0)
            lo, hi = (g, hi) if tot < want else (lo, g)
        g = 0.5 * (lo + hi)
        tab[i] = np.concatenate([[0.0], np.cumsum(first * g ** np.arange(n))])
        tab[i] *= want / max(tab[i][-1], 1e-300)  # exact total (the bisection's last digits)
    tab[-1] = H
    tab.setflags(write=False)
    return tab


def scaled_heights(H: np.ndarray, s, table: np.ndarray | None = None) -> np.ndarray:
    """(len(s), n + 1) the level heights of columns at scales `s` (0..1): CFDREQ-904's kept-first table when given,
    else every planned height times s."""
    s = np.clip(np.atleast_1d(np.asarray(s, dtype=float)), 0.0, 1.0)
    H = np.asarray(H, dtype=float)
    if table is None:
        return s[:, None] * H[None, :]
    x = s * (len(table) - 1)
    i = np.minimum(np.floor(x).astype(np.int64), len(table) - 2)
    w = (x - i)[:, None]
    return table[i] * (1.0 - w) + table[i + 1] * w


#: LAD-cfd-tmp25, LAYERS COUNTED PER SPOT (a wrapped wall, `build(stepped=True)`): where a column's room is under the
#: asked stack it keeps the whole asked layers that fit, each at its asked height, and no more - one layer fewer at a
#: time across the wall (STEP_GRADE) - instead of one count for the whole wall (the most layers 90% of the wall held:
#: 1 of 7 on a wrapped hull, every spot) or every height scaled down. A spot whose room is under one asked layer keeps
#: one thinner layer, as before. The column's scale s is then its height over the asked stack's, so every rule that
#: reads s x the stack reads the built column.
RULE_STEPPED = "LAD-cfd-tmp25"
#: no node's count more than this over a neighbour's (a step one layer high at a time)
STEP_GRADE = 1


def stepped_count(H: np.ndarray, s) -> np.ndarray:
    """(len(s),) the layers a stepped column of scale s holds: the whole asked layers under s x the stack (H[k] <= s x
    H[n]), at least 1 where s > 0, 0 where s is 0."""
    H = np.asarray(H, dtype=float)
    s = np.clip(np.atleast_1d(np.asarray(s, dtype=float)), 0.0, 1.0)
    k = np.searchsorted(H, s * float(H[-1]) * (1.0 + 1e-9), side="right") - 1
    return np.where(s > 0, np.clip(k, 1, len(H) - 1), 0).astype(np.int64)


def stepped_heights(H: np.ndarray, s) -> np.ndarray:
    """(len(s), n + 1) the level heights of stepped columns at scales `s`: the whole asked layers under s x the stack
    at their asked heights, the levels above at the column's top; under one asked layer, one layer s x the stack tall."""
    H = np.asarray(H, dtype=float)
    s = np.clip(np.atleast_1d(np.asarray(s, dtype=float)), 0.0, 1.0)
    h = s * float(H[-1])
    k = np.searchsorted(H, h * (1.0 + 1e-9), side="right") - 1
    k = np.clip(k, 0, len(H) - 1)
    out = np.minimum(H[None, :], H[k][:, None])
    thin = (k == 0) & (h > 0)
    if thin.any():
        out[thin, 1:] = h[thin][:, None]
    return out


#: CFDREQ-64 amended, A GROUP'S COLUMN IS ITS OWN STACK CUT AT ITS COUNT (16 Dec): a column lowered by a count (the
#: steps down to a bare face or a group with fewer layers) holds its group's own first c layers. Before, every column
#: was its group's full stack squeezed to the share of the planned column (top_at) and re-spaced to the first layer, so
#: a count-4 column beside a count-5 one stood 0.418 mm against its neighbour's 4th level at 0.464 (F1, 0.1 mm at 1.1
#: under a 1.3 stack): the step's tetrahedra lay flat on tilted prisms, 395 faces past 70 degrees (worst 78.8) on F1's
#: border band, 2 on F3 whose growth is the stack's (local OpenFOAM 11, wing groups case)
RULE_OWN_STACK = "CFDREQ-64"


def own_heights(H: np.ndarray, s: np.ndarray, planned: np.ndarray, own: np.ndarray, stepped: bool) -> np.ndarray:
    """(len(s), n + 1) the level heights of group columns (RULE_OWN_STACK): `planned` the columns' heights from the
    planned stack H at scales `s` (stepped_heights / scaled_heights), `own` (len(s), 2) each column's group first layer
    (mm, 0 = none: kept as planned) and growth. A stepped column of count c holds the group's own levels 0..c, its
    levels above at its top; a lowered one (not stepped) the group's own first layer and count, its growth lowered to its
    scale (profile_table). Never above the planned column's top (a taller own stack is scaled under it); a stepped column
    thinner than one planned layer is kept."""
    out = np.asarray(planned, dtype=float).copy()
    own = np.asarray(own, dtype=float).reshape(-1, 2)
    s = np.clip(np.atleast_1d(np.asarray(s, dtype=float)), 0.0, 1.0)
    H = np.asarray(H, dtype=float)
    n = len(H) - 1
    if not len(out) or n < 1:
        return out
    tot = float(H[-1])
    live = (own[:, 0] > 0) & (s > 0)
    if stepped:
        live &= s * tot >= H[1] * (1.0 - 1e-9)         # a thin one-layer column stays as planned
        c = stepped_count(H, s)
    else:
        c = np.full(len(s), n, dtype=np.int64)
    rows = np.flatnonzero(live)
    if not len(rows):
        return out
    f, g = own[rows, 0], np.maximum(own[rows, 1], 1.0)
    j = np.minimum(np.arange(n + 1)[None, :], c[rows][:, None])
    gm = g - 1.0
    safe = np.where(np.abs(gm) > 1e-12, gm, 1.0)
    lev = np.where(np.abs(gm)[:, None] > 1e-12, f[:, None] * (g[:, None] ** j - 1.0) / safe[:, None],
                   f[:, None] * j)
    if not stepped:
        for fg in np.unique(own[rows], axis=0):
            r = (own[rows] == fg).all(axis=1)
            Hg = stack_heights(fg[0], max(float(fg[1]), 1.0), n)
            lev[r] = scaled_heights(Hg, s[rows][r], profile_table(Hg))
    cap = out[rows, -1]
    over = lev[:, -1] > cap * (1.0 + 1e-9)
    if over.any():
        lev[over] = lev[over] * (cap[over] / np.maximum(lev[over, -1], 1e-300))[:, None]
    out[rows] = lev
    return out


def wall_distance(V: np.ndarray, E: np.ndarray, sources: np.ndarray) -> np.ndarray:
    """(nv,) each wall node's distance along the wall's edges (mm) to the nearest of `sources` (bool per node); inf
    where none is reached, 0 at a source."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra
    src = np.flatnonzero(np.asarray(sources, dtype=bool))
    nv = len(V)
    if not len(src) or not len(E):
        return np.full(nv, np.inf)
    w = np.maximum(np.linalg.norm(V[E[:, 1]] - V[E[:, 0]], axis=1), 1e-12)
    G = coo_matrix((np.r_[w, w], (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(nv, nv)).tocsr()
    return np.asarray(dijkstra(G, directed=False, indices=src, min_only=True), dtype=float)


def stepped_snap(H: np.ndarray, s: np.ndarray, E: np.ndarray | None = None) -> np.ndarray:
    """LAD-cfd-tmp25: scales lowered to their whole layers (s x the stack = the column built), then counts graded so no
    node holds more than STEP_GRADE layers over a neighbour's - lowering only."""
    H = np.asarray(H, dtype=float)
    s = np.asarray(s, dtype=float).copy()
    tot = max(float(H[-1]), 1e-300)
    k = stepped_count(H, s)
    whole = (s > 0) & (s * tot >= H[1] * (1.0 - 1e-9))
    s[whole] = H[k[whole]] / tot
    if E is None or not len(E):
        return s
    for _ in range(len(H) + 2):
        a, b = k[E[:, 0]], k[E[:, 1]]
        new = k.copy()
        both = (a > 0) & (b > 0)
        np.minimum.at(new, E[both, 0], b[both] + STEP_GRADE)
        np.minimum.at(new, E[both, 1], a[both] + STEP_GRADE)
        if np.array_equal(new, k):
            break
        down = new < k
        s[down] = np.minimum(s[down], H[new[down]] / tot)
        k = new
    return s


def scale_for_top(H: np.ndarray, top, table: np.ndarray | None = None, stepped: bool = False) -> np.ndarray:
    """The largest stack scale (0..1) per entry whose top layer is at most `top` (mm): FLAT_TOP's bound. `stepped`
    (LAD-cfd-tmp25): the whole asked layers whose top layer (first x growth^(k-1)) is at most `top`, at least one."""
    top = np.atleast_1d(np.asarray(top, dtype=float))
    H = np.asarray(H, dtype=float)
    if stepped:
        tot = max(float(H[-1]), 1e-300)
        dl = np.maximum.accumulate(np.diff(H))         # the tallest of the first k asked layers
        k = np.searchsorted(dl, top * (1.0 + 1e-9), side="right")     # layers whose own height fits
        return (H[np.clip(k, 1, len(H) - 1)] / tot).clip(0.0, 1.0)
    if table is None:
        return np.minimum(1.0, top / max(float(H[-1] - H[-2]), 1e-300))
    tops = table[:, -1] - table[:, -2]            # rises with the scale
    S = np.linspace(0.0, 1.0, len(table))
    return np.minimum(1.0, np.interp(top, tops, S, left=0.0, right=1.0))


def _face_normals(V, T):
    A = V[T[:, 0]]
    fn = cross(V[T[:, 1]] - A, V[T[:, 2]] - A)
    return fn, 0.5 * length(fn)


def _edges(T):
    return net_of(T, 0).edges


def _at_nodes(nodes: np.ndarray, x: np.ndarray, nv: int) -> np.ndarray:
    """(nv, 3) the rows of `x` (k, 3) added up at their nodes."""
    return np.stack([np.bincount(nodes, x[:, j], nv) for j in range(3)], axis=1)


class _Cone:
    """The least cosine between a direction per node and the normals of the node's faces (2 where it has none)."""

    def __init__(self, net: WallNet, fh: np.ndarray) -> None:
        self.start, self.faces = net.faces_at
        self.count = np.diff(self.start)
        self.normal = fh

    def worst(self, d: np.ndarray, nodes: np.ndarray) -> np.ndarray:
        """At these nodes, each on its own (`d`: a row per node of the wall)."""
        out = np.full(len(nodes), 2.0)
        has = self.count[nodes] > 0

        def of(lo: int, hi: int) -> np.ndarray:
            i = nodes[lo:hi][has[lo:hi]]
            if not len(i):
                return np.zeros(0)
            n = self.count[i]
            f = self.faces[spans(self.start, i)]
            dots = sum(np.repeat(d[i, j], n) * self.normal[f, j] for j in range(3))
            return np.minimum.reduceat(dots, np.cumsum(n) - n)
        with Rows(len(nodes)) as rows:
            out[has] = np.concatenate(rows(of))
        return out


def directions(V, T, rec: dict) -> tuple[np.ndarray, np.ndarray]:
    """(unit direction per node, visible per node): the area-weighted normal turned into the visibility cone, then
    smoothed over SMOOTH_PASSES rings where the wall is smooth (a smoothing that would leave the cone is undone)."""
    fn, _area = _face_normals(V, T)
    fh = unit(fn)
    nv = len(V)
    net = net_of(T, nv)
    corner = T.T.ravel()
    n = unit(_at_nodes(corner, np.tile(fn, (3, 1)), nv))
    cone, every = _Cone(net, fh), np.arange(nv)
    w = cone.worst(n, every)
    rec["nodes_leaning"] = int((w < VISIBLE_COS).sum())
    for _ in range(100):
        low = np.flatnonzero(w < VISIBLE_COS)
        if not len(low):
            break
        # (only the faces round a node out of its cone push it)
        t = net.faces_of(low)
        dots = np.stack([dot(n[T[t, k]], fh[t]) for k in range(3)], axis=1)
        i, k = np.nonzero(dots < VISIBLE_COS)
        push = _at_nodes(T[t[i], k], fh[t[i]] * (VISIBLE_COS - dots[i, k] + 0.02)[:, None], nv)
        n[low] = unit(n[low] + push[low])
        w[low] = cone.worst(n, low)
    # smoothing over a few rings where every face around a node is within SMOOTH_COS of the node's direction
    E = net.edges
    ends = np.concatenate([E[:, 0], E[:, 1]])
    smooth = w >= SMOOTH_COS
    for _ in range(SMOOTH_PASSES):
        cand = np.where(smooth[:, None], unit(n + 0.5 * unit(_at_nodes(ends, np.concatenate([n[E[:, 1]], n[E[:, 0]]]),
                                                                       nv))), n)
        n = np.where((cone.worst(cand, every) >= VISIBLE_COS)[:, None], cand, n)
    visible = cone.worst(n, every) >= VISIBLE_COS
    rec["nodes_without_direction"] = int((~visible).sum())
    return n, visible


#: the layer tops' edges at most this many times the wall's edges under them (TOP_SHAPE_AREA's own most, in one direction)
SPREAD_MOST = TOP_SHAPE_AREA[1]
#: the spreading goes on while a pass takes at least this share off what is still turned too fast
SPREAD_GAIN = 1e-3
#: the nodes of a piece of the wall a core turns at a time
SPREAD_ROWS = 15_000


def _mean_normal(V, T) -> np.ndarray:
    """(nv, 3) the area-weighted mean of the unit normals of each node's faces (shorter than one where they turn)."""
    fn, area = _face_normals(V, T)
    corner = T.T.ravel()
    N = _at_nodes(corner, np.tile(0.5 * fn, (3, 1)), len(V))
    return N / np.maximum(np.bincount(corner, np.tile(area, 3), len(V)), 1e-300)[:, None]


def upright_length(D, N) -> np.ndarray:
    """How much longer than its height a column along the unit direction D is: 1 over the cosine it leans at from its
    faces (their mean normal N). A layer's height is its distance off the wall - what y+ and the asked first layer are
    about - so a column leaning 45 degrees at an edge is 1.41 times as long. Never past the visibility cone's own lean."""
    return 1.0 / np.clip(dot(D, N), VISIBLE_COS, 1.0)


def spread_directions(V, T, D, reach: float, *, hold=None, out=None, rec: dict | None = None) -> np.ndarray:
    """THE COLUMNS TURN OVER THE STACK'S OWN HEIGHT, NOT OVER ONE WALL CELL. At an edge, a corner or a curve tighter than
    the stack the directions of two neighbours differ by the whole turn, so their tops (`reach` mm up) crowd inside a
    corner and fan out round an edge - within one row of wall cells, and the finer the wall the worse: the stack there had
    to be cut to about one wall cell's height, its first layer with it. Here the turn is spread along the wall: a node on
    (or next to) an edge whose tops would meet (CONVERGE_SHARE of the height where they do) or stretch past SPREAD_MOST
    takes the mean direction of its neighbours, over and over, until no such edge is left or nothing is gained - never out
    of the visibility cone (VISIBLE_COS). A wall that turns slowly against the stack is left as it was. `hold`: nodes that
    keep their direction (a rim's, in its plane); `out`: nodes with no stack."""
    D = np.asarray(D, dtype=float).copy()
    nv = len(V)
    hold = np.zeros(nv, bool) if hold is None else np.asarray(hold, dtype=bool)
    out = np.zeros(nv, bool) if out is None else np.asarray(out, dtype=bool)
    E = net_of(T, nv).edges
    E = E[~(out[E[:, 0]] | out[E[:, 1]])]
    if reach <= 0 or not len(E):
        return D
    from scipy.sparse import csr_matrix
    # every node's edges, one node after another: the far end, the pull (one over the length), how fast is too fast
    at, far, _edge = ends_at(E, nv)
    own = np.repeat(np.arange(nv), np.diff(at))
    d = V[far] - V[own]
    l2 = np.maximum(dot(d, d), 1e-300)
    w = 1.0 / np.sqrt(l2)
    meet, stretch = -reach / CONVERGE_SHARE / l2, w * reach / (SPREAD_MOST - 1.0)
    fn, _area = _face_normals(V, T)
    net = net_of(T, nv)
    f_at, faces = net.faces_at
    normal, corner = unit(fn)[faces], np.repeat(np.arange(net.nv), np.diff(f_at))
    pull = np.bincount(own, w, nv)
    turns = ~hold & ~out & (pull > 0)
    on, moved = np.zeros(nv, bool), np.ones(nv, bool)
    first = last = np.inf
    start, passes = D, 0
    # (an axis at a time: the passes are many and each reads every column's neighbours)
    X = D.T.copy()
    with Rows(nv, SPREAD_ROWS) as rows:
        # a pass works on the pieces of the wall where something still turns: what a piece reads of the others is as the
        # pass before left it
        def cut(lo: int, hi: int) -> SimpleNamespace:
            p, q = slice(at[lo], at[hi]), slice(f_at[lo], f_at[hi])
            return SimpleNamespace(
                far=far[p], own=own[p] - lo, d=d[p].T.copy(), meet=meet[p], stretch=stretch[p], corner=corner[q] - lo,
                normal=normal[q].T.copy(), over=0.0, pull=np.maximum(pull[lo:hi], 1e-300),
                near=csr_matrix((w[p], far[p], at[lo:hi + 1] - at[lo]), shape=(hi - lo, nv)))
        piece = {lo: cut(lo, hi) for lo, hi in rows.spans}

        def fast(lo: int, hi: int) -> float:
            g = piece[lo]
            if moved[lo:hi].any() or moved[g.far].any():
                along, apart = np.zeros((2, len(g.far)))
                for x, dj in zip(X, g.d, strict=True):
                    dn = x[g.far] - x[lo:hi][g.own]
                    along += dn * dj
                    apart += dn * dn
                f = np.where(along < 0, along * g.meet, np.sqrt(apart) * g.stretch)
                hot = np.flatnonzero(f > 1.0)
                on[lo:hi] = False
                on[lo:hi][g.own[hot]] = True
                g.over = 0.5 * float((f[hot] - 1.0).sum())        # (an edge is told at both its ends)
            return g.over

        def turned(lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
            g = piece[lo]
            turn = on[lo:hi].copy()
            turn[g.own[on[g.far]]] = True
            turn &= turns[lo:hi]
            if not turn.any():
                return np.zeros(0, np.int64), np.zeros((3, 0))
            new = np.stack([x[lo:hi] + (g.near @ x) / g.pull for x in X])
            new /= np.maximum(np.sqrt(new[0] ** 2 + new[1] ** 2 + new[2] ** 2), 1e-300)
            seen = new[0][g.corner] * g.normal[0] + new[1][g.corner] * g.normal[1] + new[2][g.corner] * g.normal[2]
            turn[g.corner[seen < VISIBLE_COS]] = False
            go = np.flatnonzero(turn)
            return go + lo, new[:, go]
        while True:
            over = float(sum(rows(fast)))
            if not passes:
                first = over
            if over <= 0.0 or over > last * (1.0 - SPREAD_GAIN):
                break
            last = over
            got = rows(turned)
            moved[:] = False
            for go, new in got:
                X[:, go], moved[go] = new, True
            passes += 1
            if not moved.any():
                break
    D = X.T.copy()
    if rec is not None:
        c = np.clip(dot(start, D), -1.0, 1.0)
        leans = c < 1.0 - 1e-6
        rec["spread_passes"], rec["spread_nodes"] = passes, int(leans.sum())
        rec["spread_over"] = [round(first, 3), round(min(last, over), 3)] if passes else [0.0, 0.0]
        rec["spread_turn_most_deg"] = round(float(np.degrees(np.arccos(c.min()))), 1) if leans.any() else 0.0
    return D


def lean_back(V, T, D0, D1, up, *, out=None, rec: dict | None = None) -> np.ndarray:
    """A COLUMN LEANS ONLY AS FAR AS ITS OWN CELLS STAY GOOD. `D1`: the directions as spread (spread_directions), `D0`:
    the ones they came from, `up` (nv, m + 1): the heights of the first levels as asked (0 where a node has no stack).
    Every face the lowest cells would get - between two neighbours' columns and between a column's own two cells - is
    measured before anything is built, as checkMesh will: one past CELL_ANGLE_MAX or CELL_SKEW_MAX that the spreading
    made worse takes PRISM_CUT of the turn from the columns of its two cells, over and over, there and nowhere else; at
    most back to `D0`. No height mends a lean (the cells of a squashed stack lean as far), so it is settled here; what
    the height does is the later passes'."""
    D0, D1, up = np.asarray(D0, float), np.asarray(D1, float), np.asarray(up, float)
    nv, m = len(V), up.shape[1] - 1
    turn = np.linalg.norm(D1 - D0, axis=1) > 1e-9
    if m < 1 or not turn.any():
        return D1
    N = _mean_normal(V, T)
    out = np.zeros(nv, bool) if out is None else np.asarray(out, dtype=bool)
    lay = ~out[T].all(axis=1)
    t1, t2, e, _e2 = net_of(T, nv).pairs
    turned = turn[T].any(axis=1)
    ps = np.flatnonzero(lay[t1] & lay[t2] & (turned[t1] | turned[t2]))
    pl = np.flatnonzero(lay & turned) if m > 1 else np.zeros(0, dtype=np.int64)

    def measured(D, js, jl):
        def columns(nodes):
            U = D[nodes] * upright_length(D[nodes], N[nodes])[:, None]
            return (np.stack([V[nodes] + U * up[nodes, k:k + 1] for k in range(m + 1)]),
                    np.ones((len(nodes), m), bool))
        return [x.max(axis=0) if len(x) else np.zeros(w)
                for x, w in zip(_face_measures(columns, T, t1[js], t2[js], e[js], jl, m),
                                (len(js), len(js), len(jl), len(jl)), strict=True)]
    share = np.ones(nv)
    D, passes, left = D1.copy(), 0, 0
    js, jl = ps, pl
    while len(js) or len(jl):
        got = measured(D, js, jl)
        over = [(got[0] > CELL_ANGLE_MAX) | (got[1] > CELL_SKEW_MAX), (got[2] > CELL_ANGLE_MAX) | (got[3] > CELL_SKEW_MAX)]
        ks, kl = js[over[0]], jl[over[1]]
        if not len(ks) and not len(kl):
            break
        was = measured(D0, ks, kl)
        now = [got[0][over[0]], got[1][over[0]], got[2][over[1]], got[3][over[1]]]
        hs = ((now[0] > CELL_ANGLE_MAX) & (now[0] > was[0])) | ((now[1] > CELL_SKEW_MAX) & (now[1] > was[1]))
        hl = ((now[2] > CELL_ANGLE_MAX) & (now[2] > was[2])) | ((now[3] > CELL_SKEW_MAX) & (now[3] > was[3]))
        ks, kl = ks[hs], kl[hl]
        back = np.zeros(nv, bool)
        back[T[t1[ks]].ravel()] = True
        back[T[t2[ks]].ravel()] = True
        back[T[kl].ravel()] = True
        back &= turn & (share > 0)
        left = len(ks) + len(kl)
        if not back.any():
            break
        share[back] *= PRISM_CUT
        share[share < MIN_SCALE] = 0.0
        C = D0[back] + share[back, None] * (D1[back] - D0[back])
        D[back] = unit(C)
        passes += 1
        near = back[T].any(axis=1)
        js = ps[near[t1[ps]] | near[t2[ps]]]
        jl = pl[near[pl]]
        left = 0
    if rec is not None:
        rec["lean_back_passes"], rec["lean_back_nodes"] = passes, int((share < 1.0).sum())
        rec["lean_back_faces_left"] = int(left)
        c = np.clip(dot(D0, D), -1.0, 1.0)
        rec["lean_most_deg"] = round(float(np.degrees(np.arccos(c.min()))), 1)
    return D


def settle_directions(V, T, D, up, reach: float, *, hold=None, out=None, rec: dict | None = None) -> np.ndarray:
    """The columns a stack is built on, from `directions`' own: the turn round an edge or a corner spread over the
    stack's height `reach` (spread_directions), taken back where the lowest cells, at the heights `up` asked, would lean
    too far (lean_back), and each as long as makes a height stand off the wall (upright_length)."""
    D = lean_back(V, T, D, spread_directions(V, T, D, reach, hold=hold, out=out, rec=rec), up, out=out, rec=rec)
    return D * upright_length(D, _mean_normal(V, T))[:, None]


def _gap_limits(V, T, D, reach: float, extra=None) -> np.ndarray:
    """The free distance along each node's direction to the wall (inf when nothing is met within reach). The rays are
    cast by GAP_WORKERS processes, each over its own share of the nodes (the same locator, the same answers)."""
    Vw, Tw = (V, T) if extra is None else extra
    n = len(V)
    loc = _gap_locator(Vw, Tw)
    workers = max(1, min(int(GAP_WORKERS), n // GAP_PER_WORKER))
    if workers > 1:
        import multiprocessing
        # (the locator is made before the processes are: each reads the one)
        _GAP_JOB.update(loc=loc, V=V, D=D, reach=reach)
        cuts = np.linspace(0, n, 4 * workers + 1).astype(np.int64)
        try:
            with multiprocessing.get_context("fork").Pool(workers) as pool:
                parts = pool.map(_gap_share, list(zip(cuts[:-1].tolist(), cuts[1:].tolist(), strict=True)), chunksize=1)
            return np.concatenate(parts)
        except OSError:
            pass
        finally:
            _GAP_JOB.clear()
    return _gap_rays(loc, V, D, reach, 0, n)


#: processes casting the gap rays (bodyfit_mesh sets the stage's threads); a process takes at least GAP_PER_WORKER
GAP_WORKERS = 1
GAP_PER_WORKER = 2_000
_GAP_JOB: dict = {}


def _gap_share(span: tuple[int, int]) -> np.ndarray:
    """A worker's share of the gap rays (nodes span[0] .. span[1])."""
    job = _GAP_JOB
    return _gap_rays(job["loc"], job["V"], job["D"], job["reach"], span[0], span[1])


def _gap_locator(Vw, Tw):
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    vp = vtk.vtkPoints()
    vp.SetData(numpy_to_vtk(np.ascontiguousarray(Vw, dtype=float), deep=True))
    ca = vtk.vtkCellArray()
    ca.SetCells(len(Tw), numpy_to_vtkIdTypeArray(np.hstack([np.full((len(Tw), 1), 3), Tw]).ravel().astype(np.int64),
                                                 deep=True))
    pd = vtk.vtkPolyData()
    pd.SetPoints(vp)
    pd.SetPolys(ca)
    loc = vtk.vtkStaticCellLocator()
    loc.SetDataSet(pd)
    loc.BuildLocator()
    return loc


def _gap_rays(loc, V, D, reach: float, lo: int, hi: int) -> np.ndarray:
    import vtk
    tt = vtk.reference(0.0)
    xx = [0.0] * 3
    pc = [0.0] * 3
    sid = vtk.reference(0)
    cid = vtk.reference(0)
    eps = 1e-6 * reach
    out = np.full(hi - lo, np.inf)
    for i in range(lo, hi):
        if loc.IntersectWithLine(V[i] + eps * D[i], V[i] + reach * D[i], 1e-12, tt, xx, pc, sid, cid):
            out[i - lo] = float(np.linalg.norm(np.asarray(xx) - V[i]))
    return out


def _prism_ok(P0, P1) -> np.ndarray:
    """(m,) whether each prism (bottom P0 (m,3,3), top P1) is sound: every corner tetrahedron positive, the top facing
    as the bottom, the top's area within TOP_AREA_BAND of the bottom's. A collapsed corner (top = bottom: a pyramid or
    a tetrahedron) is left out of the corner test; a prism with every corner collapsed is not sound."""
    live = (P1 != P0).any(axis=2)
    nb = cross(P0[:, 1] - P0[:, 0], P0[:, 2] - P0[:, 0])
    nt = cross(P1[:, 1] - P1[:, 0], P1[:, 2] - P1[:, 0])
    ab, at = length(nb), length(nt)
    ok = (ab > 0) & (at > 0)
    ok &= dot(nb, nt) > TOP_FACING_COS * ab * at
    r = at / np.maximum(ab, 1e-300)
    ok &= (r > TOP_AREA_BAND[0]) & (r < TOP_AREA_BAND[1])
    ok &= live.any(axis=1)
    for j in range(3):
        ok &= ~live[:, j] | (dot(nb, P1[:, j] - P0[:, 0]) > 0)
        ok &= ~live[:, j] | (dot(nt, P0[:, j] - P1[:, 0]) < 0)
    return ok


class _PrismCheck:
    """The layered triangles with a prism that is not sound (_prism_ok), as the stack stands: a prism's answer comes from
    its three columns alone, so a triangle is judged again only when one of them changed."""

    def __init__(self) -> None:
        self.s: np.ndarray | None = None
        self.wrong = np.zeros(0, bool)

    def __call__(self, stack: LayerStack) -> np.ndarray:
        T = stack.T
        if self.s is None:
            self.wrong, look = np.zeros(len(T), bool), np.flatnonzero(stack.layered)
        else:
            look = np.flatnonzero(stack.layered & (stack.s != self.s)[T].any(axis=1))
        self.s = stack.s.copy()
        if len(look):
            nodes, (Tl,) = _numbered([T[look]], len(stack.V))
            P, up = stack.columns(nodes)

            def of(lo: int, hi: int) -> np.ndarray:
                bad = np.zeros(hi - lo, bool)
                t = Tl[lo:hi]
                for k in range(stack.n):
                    # (a level over every corner's column - a stepped stack - is no prism)
                    bad |= up[t, k].any(axis=1) & ~_prism_ok(P[k][t], P[k + 1][t])
                return bad
            with Rows(len(look)) as rows:
                self.wrong[look] = np.concatenate(rows(of))
        return np.flatnonzero(self.wrong & stack.layered)


def _numbered(tables: list[np.ndarray], n: int) -> tuple[np.ndarray, list[np.ndarray]]:
    """(the ids the tables hold, each once, in order; the tables with each id's place among them)."""
    on = np.zeros(n, bool)
    for t in tables:
        on[t] = True
    ids = np.flatnonzero(on)
    at = np.empty(n, dtype=np.int64)
    at[ids] = np.arange(len(ids))
    return ids, [at[t] for t in tables]


#: rows (faces, cells, points) the stitch handles at once where it can go a block at a time
BLOCK_ROWS = 250_000


def set_scale(stack: LayerStack, nodes, to) -> None:
    """These columns' heights set (`to`, shares of the stack), one under MIN_SCALE left with no layers, and the
    neighbours tapered to them by the builder's own rules."""
    V, T = stack.V, stack.T
    E = stack.ratio_edges if stack.ratio_edges is not None else _edges(T)
    total = float(stack.H[-1])
    ds = (SLOPE_MAX * np.linalg.norm(V[E[:, 1]] - V[E[:, 0]], axis=1) / total) if total > 0 and SLOPE_MAX else None
    ms = MIN_SCALE * float(stack.H[1]) / max(total, 1e-300) if stack.stepped else MIN_SCALE
    # (the taper of these columns alone: one that stood already, by whatever rule it was grown, is as it was past it)
    top = np.ones(len(V))
    top[nodes] = to
    top[top < ms] = 0.0
    top = _ratio_limit(top, E, ds, stack.stepped)
    stack.s = np.minimum(stack.s, top)
    stack.s[stack.s < ms] = 0.0
    if stack.stepped:
        stack.s = stepped_snap(stack.H, stack.s, E)
    # a triangle made bare by the steps stays bare; one whose columns all went is bare now
    stack.layered = stack.layered & (stack.s[T] > 0).any(axis=1)
    used = np.zeros(len(V), bool)
    used[T[stack.layered].ravel()] = True
    stack.s = np.where(used, stack.s, 0.0)


def graded_counts(k: np.ndarray, E: np.ndarray, most: int) -> np.ndarray:
    """Layer counts per wall node lowered so that no node holds more than STEP_GRADE layers over a neighbour's (`E`: the edges
    between the nodes that hold layers); `most`: the largest count there is."""
    for _ in range(most):
        new = k.copy()
        np.minimum.at(new, E[:, 0], k[E[:, 1]] + STEP_GRADE)
        np.minimum.at(new, E[:, 1], k[E[:, 0]] + STEP_GRADE)
        if np.array_equal(new, k):
            break
        k = new
    return k


def cut_to(stack: LayerStack, nodes, count: int) -> None:
    """These columns hold at most the first `count` (1 or more) of their layers, each as high as it was, and the ones round
    them step up from it a layer at a time (STEP_GRADE): no other column is touched."""
    E = _edges(stack.T)
    live = stack.s > 0
    k = np.full(len(stack.V), stack.n, dtype=np.int64) if stack.cut is None else stack.cut.copy()
    k[nodes] = np.minimum(k[nodes], count)
    stack.cut = graded_counts(k, E[live[E].all(axis=1)], stack.n)


class OwnColumns:
    """WHAT STANDS ON EACH WALL NODE OF A WALL OF GROUPS: its own group's stack (first layer and growth, `own`) up to the
    layers it holds (`counts`; None: all n). Every height rule asks here how high a column stands at a scale and what
    scale keeps it under a height, never the tallest stack of the wall (22 Dec: a face of 0.29 mm layers was judged by
    another face's 0.42 mm ones, and 90 % of a bracket came out lower than it had to)."""

    def __init__(self, H: np.ndarray, own: np.ndarray, counts: np.ndarray | None) -> None:
        n = len(H) - 1
        k = np.full(len(own), n) if counts is None else np.where(counts > 0, counts, n)
        what, self.of = np.unique(np.column_stack([own[:, 0], np.maximum(own[:, 1], 1.0), k]), axis=0, return_inverse=True)
        self.of = self.of.reshape(-1)
        self.tables = []
        for first, growth, c in what:
            Hg = stack_heights(first, growth, n) if first > 0 else np.asarray(H, dtype=float)
            table = profile_table(Hg)
            if table is None:                       # (no growth to give: every height times the scale)
                table = np.linspace(0.0, 1.0, 2)[:, None] * Hg[None, :]
            c = int(c)
            self.tables.append((table[:, c], table[:, c] - table[:, c - 1]))

    def _each(self, x, read) -> np.ndarray:
        x = np.broadcast_to(np.asarray(x, dtype=float), self.of.shape)
        out = np.zeros(len(self.of))
        for i, table in enumerate(self.tables):
            on = self.of == i
            out[on] = read(x[on], table)
        return out

    def top(self, s) -> np.ndarray:
        """How high (mm) each column stands at the scale `s`."""
        return self._each(np.clip(s, 0.0, 1.0), lambda x, t: np.interp(x, np.linspace(0.0, 1.0, len(t[0])), t[0]))

    def under(self, h, last: bool = False) -> np.ndarray:
        """The largest scale at which each column stands at most `h` (mm) high; `last`: at which its last layer is that high."""
        return self._each(h, lambda x, t: np.interp(x, t[last], np.linspace(0.0, 1.0, len(t[0])), left=0.0, right=1.0))


def step_bands(stack: LayerStack, rec: dict) -> np.ndarray:
    """Level boundaries of the step's bands: from the wall up, a band closes once it is STEP_BAND_SHARE of the step's
    median edge long; a thin rest on top joins the band under it."""
    n = stack.n
    be = stack.border_edges()
    if n == 0 or not len(be):
        return np.arange(n + 1)
    L = float(np.median(np.linalg.norm(stack.V[be[:, 1]] - stack.V[be[:, 0]], axis=1)))
    want = STEP_BAND_SHARE * L
    out = [0]
    for k in range(1, n + 1):
        if stack.H[k] - stack.H[out[-1]] >= want:
            out.append(k)
    if out[-1] != n:
        if len(out) > 1:
            out[-1] = n
        else:
            out.append(n)
    rec["step_bands"] = out
    rec["step_edge_median_mm"] = round(L, 6)
    return np.array(out, dtype=np.int64)


def _skew(corners, n, c1, c2) -> np.ndarray:
    """checkMesh's face skewness (OpenFOAM primitiveMeshTools::faceSkewness): how far the face centre is from where
    the line between the two cell centres crosses the face, against the face's own reach in that direction (at
    least 0.2 of the line). `corners` (m, k, 3): the face's points. A thin side face between two skinny wall
    triangles whose columns differ in height reads skewed though its angle is small (rotor, lab 30 Nov: 4.2 at 7
    degrees)."""
    q = [corners[:, j] for j in range(corners.shape[1])]
    fc = sum(q[1:], start=q[0]) / len(q)
    d = c2 - c1
    cpf = fc - c1
    den = dot(n, d)
    sv = cpf - (dot(n, cpf) / np.where(np.abs(den) > 1e-300, den, 1e-300))[:, None] * d
    far = length(sv)
    svh = sv / np.maximum(far, 1e-300)[:, None]
    fd = 0.2 * length(d)
    for p in q:
        fd = np.maximum(fd, np.abs(dot(svh, p - fc)))
    return far / np.maximum(fd, 1e-300)


def _angle(n, d) -> np.ndarray:
    c = np.abs(dot(n, d)) / np.maximum(length(n) * length(d), 1e-300)
    return np.degrees(np.arccos(np.clip(c, 0.0, 1.0)))


def cell_angles(stack: LayerStack) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The out-of-square angle (checkMesh's non-orthogonality, degrees) and the skewness of every face between two
    layer cells: (angles, the wall nodes of the two cells either side (k, 6), side face or not, skewness), side faces
    then level faces."""
    n, T, lay = stack.n, stack.T, stack.layered
    if n == 0 or not lay.any():
        return np.zeros(0), np.zeros((0, 6), dtype=np.int64), np.zeros(0, bool), np.zeros(0)
    t1, t2, e, _e2 = net_of(T, len(stack.V)).pairs
    both = lay[t1] & lay[t2]
    t1, t2, tl = t1[both], t2[both], np.flatnonzero(lay)
    sa, ss, la, ls = _face_measures(stack.columns, T, t1, t2, e[both], tl, n)
    who = [np.hstack([T[t1], T[t2]])] * n + [np.hstack([T[tl], T[tl]])] * (n - 1)
    return (np.concatenate([sa.ravel(), la.ravel()]), np.vstack(who), np.arange(sa.size + la.size) < sa.size,
            np.concatenate([ss.ravel(), ls.ravel()]))


#: what measuring one face of a level holds, bytes (its corners, its cells' centres, the terms of its skewness)
FACE_BYTES = 1000
#: the faces a core measures at a time
FACE_ROWS = 20_000


def _face_measures(columns, T, t1, t2, e, tl, n) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """cell_angles' numbers for the side faces between layered triangles t1 | t2 on edge e (a row to a level k < n) and
    for the level faces of layered triangles tl (a row to a level k < n - 1): (side angles, side skewness, level angles,
    level skewness). A face's numbers come from its two cells' columns alone, and only those are asked for (`columns`, as
    LayerStack.columns)."""
    tris, (i1, i2, il) = _numbered([t1, t2, tl], len(T))
    nodes, (Tr, e) = _numbered([T[tris], e], int(T.max()) + 1 if len(T) else 0)
    P, up = columns(nodes)
    m = np.empty((n + 1, len(tris), 3))
    sa, ss = np.zeros((2, n, len(t1)))
    la, ls = np.zeros((2, max(n - 1, 0), len(tl)))

    def middle(k: int, lo: int, hi: int) -> None:
        t = Tr[lo:hi]
        m[k, lo:hi] = (P[k][t[:, 0]] + P[k][t[:, 1]] + P[k][t[:, 2]]) / 3

    def centre(k: int, t: np.ndarray) -> np.ndarray:
        return m[k][t] * 0.5 + m[k + 1][t] * 0.5

    def side(k: int, lo: int, hi: int) -> None:
        a, b = e[lo:hi, 0], e[lo:hi, 1]
        a0, b0, a1, b1 = P[k][a], P[k][b], P[k + 1][a], P[k + 1][b]
        nq = cross(b1 - a0, a1 - b0)                       # the quad's normal (its diagonals)
        live = length(nq) > 0
        c1, c2 = centre(k, i1[lo:hi]), centre(k, i2[lo:hi])
        sa[k, lo:hi] = np.where(live, _angle(nq, c2 - c1), 0.0)
        ss[k, lo:hi] = np.where(live, _skew(np.stack([a0, b0, b1, a1], axis=1), nq, c1, c2), 0.0)

    def level(k: int, lo: int, hi: int) -> None:
        r = il[lo:hi]
        t = Tr[r]
        q = P[k + 1][t]
        nt = cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
        # LAD-cfd-tmp25: over every corner's column (a stepped stack) the level is the top - no face between cells
        face = up[t, k + 1].any(axis=1)
        c1, c2 = centre(k, r), centre(k + 1, r)
        la[k, lo:hi] = np.where(face, _angle(nt, c2 - c1), 0.0)
        ls[k, lo:hi] = np.where(face, _skew(q, nt, c1, c2), 0.0)
    # (every level, a piece of the wall at a time, on this process's cores)
    for jobs in ([(middle, k, len(tris)) for k in range(n + 1)],
                 [(side, k, len(t1)) for k in range(n)] + [(level, k, len(tl)) for k in range(n - 1)]):
        pieces = [(f, k, lo, min(lo + FACE_ROWS, w)) for f, k, w in jobs for lo in range(0, w, FACE_ROWS)]
        if sum(w for _f, _k, w in jobs) < FACE_ROWS:
            for f, *at in pieces:
                f(*at)
        else:
            list(in_order(lambda j: j[0](*j[1:]), pieces, piece_bytes=FACE_BYTES * FACE_ROWS, room_bytes=float("inf")))
    return sa, ss, la, ls


class _FaceCheck:
    """The faces between layer cells as build's pass reads them (`cell_angles`), of the stack and of the stack
    squashed flat, kept from pass to pass: a pass measures again only the faces next to a column that changed - a
    face's numbers come from its two cells' columns alone, so they are the numbers of measuring every face again."""

    def __init__(self) -> None:
        self.s: np.ndarray | None = None
        self.layered: np.ndarray | None = None
        self.real: list[np.ndarray] = []
        self.flat: list[np.ndarray] = []

    def update(self, stack: LayerStack) -> None:
        T, lay = stack.T, stack.layered
        # (a stepped stack squashed keeps every level: the reference for the faces the real one has)
        flat = replace(stack, s=stack.s * 1e-3, stepped=False, cut=None)
        if self.s is None or self.layered is None or (lay & ~self.layered).any():
            t1, t2, e, _e2 = net_of(T, len(stack.V)).pairs
            both = lay[t1] & lay[t2]
            self.t1, self.t2, self.e, self.tl = t1[both], t2[both], e[both], np.flatnonzero(lay)
            for st, out in ((stack, self.real), (flat, self.flat)):
                out[:] = _face_measures(st.columns, T, self.t1, self.t2, self.e, self.tl, stack.n)
        else:
            if not np.array_equal(lay, self.layered):
                # (the faces of a triangle made bare are none now)
                ks, kl = lay[self.t1] & lay[self.t2], lay[self.tl]
                self.t1, self.t2, self.e, self.tl = self.t1[ks], self.t2[ks], self.e[ks], self.tl[kl]
                for out in (self.real, self.flat):
                    out[:] = [out[0][:, ks], out[1][:, ks], out[2][:, kl], out[3][:, kl]]
            ch = (stack.s != self.s)[T].any(axis=1)
            ps, pl = np.flatnonzero(ch[self.t1] | ch[self.t2]), np.flatnonzero(ch[self.tl])
            if len(ps) or len(pl):
                for st, out in ((stack, self.real), (flat, self.flat)):
                    got = _face_measures(st.columns, T, self.t1[ps], self.t2[ps], self.e[ps], self.tl[pl], stack.n)
                    for old, new, sel in zip(out, got, (ps, ps, pl, pl), strict=True):
                        old[:, sel] = new
        self.s = stack.s.copy()
        self.layered = lay.copy()

    def past(self, limit: float, T: np.ndarray) -> tuple[int, np.ndarray]:
        """(how many faces are out of square past `limit`, the wall nodes of their two cells)."""
        sa, la = self.real[0] > limit, self.real[2] > limit
        js, jl = sa.any(axis=0), la.any(axis=0)
        return int(sa.sum() + la.sum()), np.unique(np.concatenate([T[self.t1[js]].ravel(), T[self.t2[js]].ravel(),
                                                                   T[self.tl[jl]].ravel()]))

    def bad(self, T: np.ndarray) -> tuple[np.ndarray, int, int]:
        """(the wall nodes (k, 6) of the two cells of every face past the limits, how many such faces, level faces
        past CELL_ANGLE_MAX) - the faces `build` lowers the columns of."""
        sa, ss, la, ls = self.real
        fa, fs, _fla, fls = self.flat
        bs = (sa > CELL_ANGLE_MAX) & (sa > fa + CELL_ANGLE_OVER_FLAT)
        bs |= (ss > CELL_SKEW_MAX) & (ss > fs + 0.5)
        bl = (ls > CELL_SKEW_MAX) & (ls > fls + 0.5)
        _k, js = np.where(bs)
        _k, jl = np.where(bl)
        w = np.vstack([np.hstack([T[self.t1[js]], T[self.t2[js]]]), np.hstack([T[self.tl[jl]], T[self.tl[jl]]])])
        return w, int(bs.sum() + bl.sum()), int((la > CELL_ANGLE_MAX).sum())

    def sharp_edges(self) -> np.ndarray:
        """LAD-cfd-tmp84: the wall edges (k, 2) under a side face skewed past SHARP_EDGE_SKEW by the edge's angle
        alone (squashed flat it is past SHARP_EDGE_SKEW - SHARP_EDGE_FLAT_SLACK too, so lowering cannot square it)."""
        if not self.real or not self.real[1].size:
            return np.zeros((0, 2), dtype=np.int64)
        ss, fs = self.real[1], self.flat[1]
        hit = ((ss > SHARP_EDGE_SKEW) & (fs > SHARP_EDGE_SKEW - SHARP_EDGE_FLAT_SLACK)).any(axis=0)
        return self.e[hit]

    def level_bad(self, T: np.ndarray) -> tuple[np.ndarray, int]:
        """(the wall nodes of the triangles with a level face past LEVEL_ANGLE_MAX and past its squashed-flat angle +
        CELL_ANGLE_OVER_FLAT, how many such faces) - the columns `build` lowers by PRISM_CUT."""
        la, fla = self.real[2], self.flat[2]
        if not la.size:
            return np.zeros(0, dtype=np.int64), 0
        bv = (la > LEVEL_ANGLE_MAX) & (la > fla + CELL_ANGLE_OVER_FLAT)
        _k, jv = np.where(bv)
        return np.unique(T[self.tl[jv]].ravel()), int(bv.sum())


def _sharp_edge_record(V, se: np.ndarray, nodes: np.ndarray, rec: dict) -> None:
    """LAD-cfd-tmp84's record and sentence: how many nodes, how long the edges (mm), a few places (largest runs
    first, by edges joined end to end)."""
    L = np.linalg.norm(V[se[:, 1]] - V[se[:, 0]], axis=1)
    # runs of edges sharing nodes (a small union-find over the edges' nodes)
    ids, inv = np.unique(se.ravel(), return_inverse=True)
    par = np.arange(len(ids))

    def root(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i
    for a, b in inv.reshape(-1, 2):
        ra, rb = root(a), root(b)
        if ra != rb:
            par[max(ra, rb)] = min(ra, rb)
    run = np.array([root(i) for i in inv.reshape(-1, 2)[:, 0]])
    runs = []
    for r in np.unique(run):
        sel = run == r
        mid = 0.5 * (V[se[sel, 0]] + V[se[sel, 1]])
        runs.append((float(L[sel].sum()), [round(float(v), 2) for v in mid.mean(axis=0)]))
    runs.sort(key=lambda x: (-x[0], x[1]))
    rec["sharp_edge_rule"] = RULE_SHARP_EDGE
    rec["sharp_edge_nodes"] = int(nodes.sum())
    rec["sharp_edge_mm"] = round(float(L.sum()), 3)
    rec["sharp_edge_runs"] = len(runs)
    rec["sharp_edge_places_mm"] = [p for _l, p in runs[:SHARP_EDGE_PLACES]]
    near = runs[0][1]
    rec["sharp_edge_words"] = (
        f"Along {float(L.sum()):.3g} mm of sharp edges ({len(runs)} place{'' if len(runs) == 1 else 's'}, the longest "
        f"near {', '.join(f'{v:g}' for v in near)} mm) the wall layers thin down and end just before the edge: the "
        "edge is too sharp for layer cells to meet across it cleanly, so ordinary cells fill the edge itself.")


def _ratio_limit(s: np.ndarray, E: np.ndarray, ds: np.ndarray | None = None, stepped: bool = False) -> np.ndarray:
    """No layered node more than NEIGHBOUR_RATIO times a layered neighbour's height, and none over STEP_FOOT beside a
    node with no layers: the stack tapers down to a step, it does not end in a cliff. `ds` (per edge): the most two
    neighbours' scales may differ (SLOPE_MAX of the edge's length against the stack) - the layer top never slopes
    more than that against the wall, so its faces stay parallel to the wall's. `stepped` (LAD-cfd-tmp25): two layered
    neighbours are graded by their counts instead (stepped_snap: one layer at a time) - a ratio would take a whole
    region down to the one layer of its thinnest node (one layer to two is a ratio of 1 + growth)."""
    e0, e1 = E[:, 0], E[:, 1]
    look: np.ndarray | slice = slice(None)
    for _ in range(2000):
        a, b = e0[look], e1[look]
        sa, sb = s[a], s[b]
        new = s.copy()
        for x, sx, sy in ((a, sa, sb), (b, sb, sa)):
            cap = np.where(sy > 0, np.inf if stepped else NEIGHBOUR_RATIO * sy, STEP_FOOT)
            if ds is not None:
                cap = np.minimum(cap, sy + ds[look])
            k = np.flatnonzero(sx > cap)
            np.minimum.at(new, x[k], cap[k])
        moved = new != s
        if np.allclose(new[moved], s[moved]):
            break
        s = new
        # (an edge with neither end moved holds as it did)
        look = np.flatnonzero(moved[e0] | moved[e1])
    return s


def _min_angle(P0, P1, P2) -> np.ndarray:
    out = np.full(len(P0), np.pi)
    for a, b, c in ((P0, P1, P2), (P1, P2, P0), (P2, P0, P1)):
        u, v = b - a, c - a
        cos = dot(u, v) / np.maximum(length(u) * length(v), 1e-300)
        out = np.minimum(out, np.arccos(np.clip(cos, -1.0, 1.0)))
    return out


#: LAD-cfd-tmp27, THE STACK WRAPS ROUND A CONVEX CURVE: a convex curve only fans the stack out - the top may grow up to
#: TOP_FAN_AREA times its wall triangle with its shape kept (the prism check holds 5), and the shape rules never take a
#: column to nothing: they stop at the least stack. A wing's nose (3.2 mm radius, 0.6 mm rows, an
#: 18 mm stack) had no layers - tetrahedra on the wall, 91.9% coverage - and Windsor's rounded edges the same
TOP_FAN_AREA = 4.5


#: a layer or a stack is as asked down to this share of it (thinner is said, with why); the ONE rule, by the wall's area.
#: Counted at 0.999 of it at a triangle's lowest corner, a wall read as far lower than it is: most of it stands
#: at 95% or more, and what is lower lies at its edges and roots
FIRST_SHORT = 0.95


def _node_area(T, area, n: int) -> np.ndarray:
    """Each wall node's share of the wall: a third of every triangle on it."""
    return np.bincount(np.asarray(T).ravel(), np.repeat(np.asarray(area) / 3.0, 3), n)


#: LAD-cfd-tmp31, THE CURVE RULE STEPS DOWN WHERE IT BREAKS THE LIMIT: where a face between two layer cells kept or
#: raised by tmp27 is past FAN_FACE_MAX once built, those columns go back to the height the shape rules gave before
#: tmp27 (at most), there alone - the stack still wraps round every curve where it stays inside the limit. The hull's
#: tiny triangles at sharp seams (0.14 mm wall cells, skewed already when squashed flat) kept a stack under tmp27 and
#: gave 991 side faces past 70 degrees, worst 86.2 (19 before tmp27; lab, 5 Dec)
RULE_FAN_LOCAL = "LAD-cfd-tmp31"
FAN_FACE_MAX = 68.0         # degrees: under the 70 the verdict holds, with room for the polyMesh's own centres
FAN_UNDO_PASSES = 6


def _floor_shape(s: np.ndarray, live0: np.ndarray, ms: float, plain: bool = False) -> np.ndarray:
    """LAD-cfd-tmp27: a shape rule's lowering stops at the least stack `ms` on a column that had one; with `plain`
    (the rules as before tmp27), under `ms` is no column."""
    s = np.asarray(s, dtype=float).copy()
    low = s < ms
    if not plain:
        s[low & live0] = ms
        s[low & ~live0] = 0.0
    else:
        s[low] = 0.0
    return s


def _shape_heights(V, T, D, s, H, E, rec, ds=None, table=None, stepped: bool = False,
                   ms: float = MIN_SCALE, plain: bool = False, even=1.0, cols: OwnColumns | None = None) -> np.ndarray:
    """The two shape rules (FLAT_TOP, TOP_SHAPE_*): the layers stop growing where the next would stand taller than the
    first cell on it, and the stack is lowered where its top triangle would be stretched, crowded or turned. `table`:
    CFDREQ-904's kept-first heights. `even`: the scale of a column of its count of first layers - the width of the wall
    never takes a column under it, so the first layer stays the one asked. `plain`: lower rules (STEP_BACK_FLAT, no
    fan, no floor) - the height tmp31 steps a column back down to where a face between its cells is out of square.
    `cols`: a wall of groups, each column judged by its own last layer and its own top."""
    n = len(H) - 1
    if n == 0:
        return s
    _, area = _face_normals(V, T)
    if plain:
        root = np.full(len(V), np.inf)
        np.minimum.at(root, T.ravel(), np.repeat(np.sqrt(area), 3))
    else:
        root = node_width(V, T)               # LAD-cfd-tmp35: the spot's own width (NODE_WIDTH), not its one sliver's
    room = (STEP_BACK_FLAT if plain else FLAT_TOP) * np.where(np.isfinite(root), root, 1e300)
    flat = scale_for_top(H, room, table, stepped) if cols is None else cols.under(room, last=True)

    def tops() -> np.ndarray:
        return s * H[-1] if cols is None else cols.top(s)
    if not plain and not stepped:
        flat = np.maximum(flat, np.minimum(1.0, even))
    live0 = s > 0
    rec["flat_top"] = round(FLAT_TOP, 4)
    # (the share of the WALL, by area: most of a part's points can be a small part of its wall: its small cells are many)
    its = _node_area(T, area, len(V)) * live0
    low = (flat < FIRST_SHORT * s) & (its > 0)
    rec["wall_share_lowered_flat_top"] = round(float(its[low].sum() / max(float(its.sum()), 1e-300)), 4)
    if low.any():
        # (what the stack comes down to there, of its height: the growth it is built with)
        from meshpipeline.engines.cell_size import middle
        rec["lowered_flat_top_to"] = round(float(middle(flat[low] / s[low], its[low])), 4)
    s = _ratio_limit(np.minimum(s, flat), E, ds, stepped)
    s = _floor_shape(s, live0, ms, plain)
    if stepped:
        s = stepped_snap(H, s, E)
    base_ang = _min_angle(V[T[:, 0]], V[T[:, 1]], V[T[:, 2]])
    lowered = 0
    # LAD-cfd-tmp27: a top grown wider than its wall triangle with its shape kept is a convex curve fanning the
    # stack out - held only to TOP_FAN_AREA (under the prism check's own band), never to TOP_SHAPE_AREA's 2
    hi = TOP_FAN_AREA if not plain else TOP_SHAPE_AREA[1]
    bad = np.zeros(len(T), bool)
    look = np.arange(len(T))

    def shape_lost(lo: int, up: int) -> np.ndarray:
        r = look[lo:up]
        t = T[r]
        A, B, C = (V[t[:, k]] + D[t[:, k]] * high[t[:, k]][:, None] for k in range(3))
        grown = 0.5 * length(cross(B - A, C - A)) / np.maximum(area[r], 1e-300)
        return (s[t] > 0).any(axis=1) & ((grown < TOP_SHAPE_AREA[0]) | (grown > hi)
                                         | (_min_angle(A, B, C) < TOP_SHAPE_ANGLE * base_ang[r]))
    for it in range(TOP_SHAPE_PASSES):
        high = tops()
        with Rows(len(look)) as rows:
            bad[look] = np.concatenate(rows(shape_lost))
        rec[f"top_shape_bad_pass_{it}"] = int(bad.sum())
        if not bad.any():
            break
        nodes = np.unique(T[bad].ravel())
        lowered += len(nodes)
        was = s.copy()
        s[nodes] *= TOP_SHAPE_CUT
        s = _floor_shape(s, live0, ms, plain)
        s = _ratio_limit(s, E, ds, stepped)
        if stepped:
            s = stepped_snap(H, s, E)
        look = np.flatnonzero((s != was)[T].any(axis=1))         # (the others' tops stand as they did)
    rec["nodes_lowered_top_shape"] = int(lowered)
    # a wrinkled layer top hands the filler a wrinkled surface: the peaks are lowered (never a node raised)
    before = s.copy()
    # a stepped stack's steps are graded one layer at a time already (stepped_snap): no peaks to lower
    live = E[(s[E[:, 0]] > 0) & (s[E[:, 1]] > 0)]
    a, b = live[:, 0], live[:, 1]
    cnt = (np.bincount(a, minlength=len(s)) + np.bincount(b, minlength=len(s))).astype(float)
    for _ in range(0 if stepped else SMOOTH_HEIGHT_PASSES):
        tot = np.bincount(a, s[b], len(s)) + np.bincount(b, s[a], len(s))
        s = np.where(cnt > 0, np.minimum(s, (1.0 + SMOOTH_HEIGHT_SLACK) * tot / np.maximum(cnt, 1.0)), s)
    s = _floor_shape(s, live0, ms, plain)
    if stepped:
        s = stepped_snap(H, s, E)
    rec["nodes_lowered_smooth"] = int((s < before - 1e-12).sum())
    rec["top_wrinkle_p99_deg"] = _wrinkle(V, T, D, tops() / max(float(H[-1]), 1e-300), H)
    return s


def _fan_local_undo(stack: LayerStack, s_plain: np.ndarray, E, ds, ms: float, carries, rec: dict,
                    faces: _FaceCheck) -> None:
    """LAD-cfd-tmp31: the faces between layer cells measured as built; where one is past FAN_FACE_MAX and a column of
    its two cells stands higher than the pre-tmp27 rules let it (s_plain), those columns step back down to that height
    - there alone, a pass at a time. Recorded: the nodes stepped down, the faces past before and after, and where.
    `faces`: the stack's faces as last measured."""
    undone = np.zeros(len(stack.s), bool)

    def past() -> tuple[int, np.ndarray]:
        if not stack.layered.any():
            return 0, np.zeros(0, np.int64)
        faces.update(stack)
        return faces.past(FAN_FACE_MAX, stack.T)
    left, nodes = past()
    first = left
    for _ in range(FAN_UNDO_PASSES):
        if not left:
            break
        nodes = nodes[stack.s[nodes] > s_plain[nodes] + 1e-12]
        if not len(nodes):
            break
        keep_s, keep_lay = stack.s.copy(), stack.layered.copy()
        stack.s[nodes] = s_plain[nodes]
        stack.s[stack.s < ms] = 0.0
        stack.s = _ratio_limit(stack.s, E, ds, stack.stepped)
        stack.s[stack.s < ms] = 0.0
        if stack.stepped:
            stack.s = stepped_snap(stack.H, stack.s, E)
        stack.layered = carries(stack.s)
        left2, nodes2 = past()
        if left2 >= left:
            # a face skewed already on the wall itself: stepping down does not square it - the pass is taken back
            stack.s, stack.layered = keep_s, keep_lay
            break
        undone[nodes] = True
        left, nodes = left2, nodes2
    rec["fan_rule"] = RULE_FAN_LOCAL
    rec["fan_undo_nodes"] = int(undone.sum())
    rec["fan_faces_past_before"] = int(first or 0)
    rec["fan_faces_past_after"] = left
    if undone.any():
        # where: the stepped-down nodes grouped on a coarse grid (a twentieth of the wall's size), the biggest groups
        P = stack.V[undone]
        cell = max(float(np.ptp(stack.V, axis=0).max()) / 20.0, 1e-9)
        key, inv, cnt = np.unique(np.floor(P / cell).astype(np.int64), axis=0, return_inverse=True, return_counts=True)
        top = np.argsort(-cnt)[:8]
        rec["fan_undo_at_mm"] = [{"at": P[inv.ravel() == g].mean(axis=0).round(2).tolist(), "nodes": int(cnt[g])}
                                 for g in top]


def _wrinkle(V, T, D, s, H) -> float:
    """How much more the layer top folds than the wall across an edge (99th percentile, degrees)."""
    Ptop = V + D * (s * H[-1])[:, None]
    live = (s[T] > 0).any(axis=1)

    a, b, _e1, _e2 = net_of(T, len(V)).pairs
    ok = live[a] & live[b]
    if not ok.any():
        return 0.0
    a, b = a[ok], b[ok]

    def turn(P):
        n = unit(_face_normals(P, T)[0])
        return np.degrees(np.arccos(np.clip(dot(n[a], n[b]), -1, 1)))
    return round(float(np.percentile(turn(Ptop) - turn(V), 99)), 2)


def _node_edge(V, E) -> np.ndarray:
    """The mean length of the wall edges at each node (the size the filler's first cells take there)."""
    ends = np.concatenate([E[:, 0], E[:, 1]])
    L = length(V[E[:, 1]] - V[E[:, 0]])
    return np.bincount(ends, np.tile(L, 2), len(V)) / np.maximum(np.bincount(ends, minlength=len(V)), 1.0)


def _slot_height(gap, edge, sides: float) -> np.ndarray:
    """LAD-cfd-26: the most a stack may stand in a slot `gap` wide whose other side carries a stack too (`sides` 2)
    or none (1, the floor): GAP_SHARE of the gap, and no more than leaves the filler a core of SLOT_CORE x the wall
    edge there - down to SLOT_FLOOR of the gap (a thin stack); SLOT_BARE, off, would leave a thinner slot bare."""
    h = GAP_SHARE * gap
    if SLOT_CORE is None:
        return h
    fin = np.isfinite(gap)
    g = np.where(fin, gap, 0.0)
    core = (g - SLOT_CORE * edge) / sides
    out = np.where(fin, np.minimum(h, np.maximum(core, SLOT_FLOOR * g)), np.inf)
    if SLOT_BARE is not None:
        out = np.where(fin & (g < SLOT_BARE * edge), 0.0, out)
    return out


def _on_floor(V, floor) -> np.ndarray:
    """The wall nodes on the floor (a body on the ground: where its wall meets the floor), to the STL's precision."""
    tol = 1e-6 * max(float(np.ptp(V, axis=0).max()), float(np.abs(V).max()), 1e-30)
    return np.abs(V[:, int(floor[0])] - float(floor[1])) <= tol


def _floor_gap(V, D, floor) -> np.ndarray:
    """The distance along each node's direction to the floor plane (inf for a direction away from it)."""
    ax, at, side = int(floor[0]), float(floor[1]), int(floor[2])
    above = np.maximum(side * (V[:, ax] - at), 0.0)
    down = -side * D[:, ax]
    return np.where(down > 1e-12, above / np.where(down > 1e-12, down, 1.0), np.inf)


#: THE STACK MEETS ANOTHER BOUNDARY PLANE (build's `meets`: an internal wall's opening caps; the ground under a body):
#: the wall's layers run straight into it, as every production layer mesher does - a node on the wall's rim in that
#: plane keeps its stack, grown along its direction turned INTO the plane, so the prisms' sides on the rim lie on the
#: plane (that boundary's own faces: a ring of quads per layer) and what is inside the ring of their tops is the
#: boundary's to close. No taper to the rim, no flat cells where the wall meets it. A rim node whose turned direction
#: leaves the visibility cone (the wall meets the plane at a shallow angle: about 25 degrees and under) has no layers
#: (the taper, as before); the stack in the plane is held to the room across the rim (the slot rule, LAD-cfd-26, on the
#: rim's own polygon); and a column whose top passes through the plane inside the rim is cut like a crossing.
#: A lid that is not flat (on a round pipe's outside, across a skew mouth) is met the same way along its own surface
#: (lid_surface.Lid, the meet's "lid").
#: a point this share of the first layer past the plane is through it
MEET_THROUGH_SHARE = 0.01


def _plane_frame(normal) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    nn = np.asarray(normal, float)
    nn = nn / max(float(np.linalg.norm(nn)), 1e-300)
    a = np.eye(3)[int(np.argmin(np.abs(nn)))]
    u = np.cross(nn, a)
    u /= max(float(np.linalg.norm(u)), 1e-300)
    return nn, u, np.cross(nn, u)


def _open_loops(T: np.ndarray, nodes: np.ndarray) -> list[np.ndarray]:
    """The loops of the wall's open edges (on one triangle only) with both ends among `nodes`; raises ValueError where
    they do not chain into simple loops (a rim that touches itself)."""
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    k = np.sort(E, axis=1)
    _u, inv, cnt = np.unique(k, axis=0, return_inverse=True, return_counts=True)
    e = E[cnt[inv.ravel()] == 1]
    on = np.zeros(int(max(int(T.max()) + 1, int(np.max(nodes)) + 1 if len(nodes) else 1)), bool)
    on[np.asarray(nodes, np.int64)] = True
    e = e[on[e[:, 0]] & on[e[:, 1]]]
    nxt: dict[int, list[int]] = {}
    for a, b in e.tolist():
        nxt.setdefault(a, []).append(b)
        nxt.setdefault(b, []).append(a)
    if any(len(v) != 2 for v in nxt.values()):
        raise ValueError("the rim is not a set of simple loops")
    seen: set[int] = set()
    loops = []
    for s0 in sorted(nxt):
        if s0 in seen:
            continue
        loop, prev, cur = [s0], -1, s0
        seen.add(s0)
        while True:
            a, b = nxt[cur]
            nx = b if a == prev else a
            if nx == s0:
                break
            if nx in seen:
                raise ValueError("the rim is not a set of simple loops")
            loop.append(nx)
            seen.add(nx)
            prev, cur = cur, nx
        loops.append(np.array(loop, np.int64))
    return loops


def _inside_2d(q: np.ndarray, polys: list[np.ndarray]) -> np.ndarray:
    """Even-odd: which points q (k, 2) lie inside the loops (each (m, 2))."""
    q = np.asarray(q, float).reshape(-1, 2)
    odd = np.zeros(len(q), bool)
    for p in polys:
        a, b = p, np.roll(p, -1, axis=0)
        for (x1, y1), (x2, y2) in zip(a.tolist(), b.tolist(), strict=True):
            c = (y1 > q[:, 1]) != (y2 > q[:, 1])
            with np.errstate(divide="ignore", invalid="ignore"):
                xs = x1 + (q[:, 1] - y1) * (x2 - x1) / (y2 - y1)
            odd ^= c & (q[:, 0] < xs)
    return odd


def _meet_room(V: np.ndarray, D: np.ndarray, m: dict) -> np.ndarray:
    """The free distance in the plane from each of the meet's nodes along its (turned) direction to its own rim's
    other edges (inf where nothing is met): the room the stack has across the rim."""
    nn, u, v = _plane_frame(m["normal"])
    nodes = np.asarray(m["nodes"], np.int64)
    out = np.full(len(nodes), np.inf)
    segs = [(lp, np.roll(lp, -1)) for lp in m["loops"]]
    if not segs:
        return out
    A = np.concatenate([s[0] for s in segs])
    B = np.concatenate([s[1] for s in segs])
    a2 = np.c_[V[A] @ u, V[A] @ v]
    b2 = np.c_[V[B] @ u, V[B] @ v]
    p2 = np.c_[V[nodes] @ u, V[nodes] @ v]
    d2 = np.c_[D[nodes] @ u, D[nodes] @ v]
    for i in range(len(nodes)):
        e = b2 - a2
        den = d2[i, 0] * e[:, 1] - d2[i, 1] * e[:, 0]
        w = a2 - p2[i]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (w[:, 0] * e[:, 1] - w[:, 1] * e[:, 0]) / den
            r = (w[:, 0] * d2[i, 1] - w[:, 1] * d2[i, 0]) / den
        hit = (np.abs(den) > 1e-14) & (t > 1e-12) & (r >= 0) & (r <= 1) & (A != nodes[i]) & (B != nodes[i])
        if hit.any():
            out[i] = float(t[hit].min())
    return out


def _lid_bend(meets: list[dict], V, D, reach: float) -> np.ndarray | None:
    """LayerStack.bend of the rims whose opening is curved; None with none."""
    out = None
    for m in meets:
        if m.get("lid") is not None:
            out = np.zeros((len(V), 2, 3)) if out is None else out
            out[m["nodes"]] = m["lid"].bend(V[m["nodes"]], D[m["nodes"]], reach)
    return out


def _through_meets(stack: LayerStack) -> np.ndarray:
    """The live nodes whose top stands past a meet's plane (MEET_THROUGH_SHARE of the first layer) over the inside of
    that meet's rim or within the stack's height of the rim (a wall meeting the plane at a shallow angle: the columns
    next to the rim lean through the plane just beside it, 157702): their stack would lift the layer top through the
    boundary the plane is."""
    if not stack.meets or stack.n == 0:
        return np.zeros(0, np.int64)
    live = stack.live_nodes()
    top = stack.at(live, stack.s[live] * stack.H[-1])
    tol = MEET_THROUGH_SHARE * float(stack.H[1])
    reach = float(stack.H[-1])
    out = []
    for m in stack.meets:
        nn, u, v = _plane_frame(m["normal"])
        lid = m.get("lid")
        if lid is None:
            cand = np.where((top - m["origin"]) @ nn > tol)[0]
        else:
            # (the lid is closed anew through the tops of its own rim's columns: what stands past those, not they)
            sd, own_ = lid.past(top), np.isin(live, m["nodes"])
            off = float(np.abs(sd[own_]).max()) if own_.any() else 0.0
            cand = np.where((sd > tol + off) & ~own_)[0]
        if not len(cand):
            continue
        polys = [np.c_[stack.V[lp] @ u, stack.V[lp] @ v] for lp in m["loops"]]
        q = np.c_[top[cand] @ u, top[cand] @ v]
        near = _inside_2d(q, polys)
        for p in polys:
            a, b = p, np.roll(p, -1, axis=0)
            ab = b - a
            for i in np.where(~near)[0]:
                t = np.clip(np.einsum("ij,ij->i", q[i] - a, ab) / np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-300),
                            0.0, 1.0)
                if float(np.min(np.linalg.norm(a + t[:, None] * ab - q[i], axis=1))) <= reach:
                    near[i] = True
        out.append(live[cand[near]])
    return np.unique(np.concatenate(out)) if out else np.zeros(0, np.int64)


#: CFDREQ-56: a counted column's top layer sits this far under FLAT_TOP of the node's own width
RULE_LOCAL_PLAN = "CFDREQ-56"
LOCAL_PLAN_MARGIN = 0.9


#: LAD-cfd-tmp35, THE COUNT FROM THE SPOT'S OWN WIDTH, AND THE GROWTH BEFORE THE COUNT: on a wrapped wall a node's room was
#: FLAT_TOP of its SMALLEST face, so one sliver beside it decided its count (vehicle: node minimum 0.33 mm against a 3.1
#: mm median face). NODE_WIDTH "mean": the area-weighted mean width of the node's own faces. And where the asked count
#: does not fit under the cap at the asked growth, the growth is lowered toward GROWTH_FLOOR (first height kept: it
#: carries the y+) as far as that fits more layers over the wall (fit_growth), before layers are dropped
RULE_LOCAL_COUNT = "LAD-cfd-tmp35"
NODE_WIDTH = "mean"
GROWTH_FLOOR = 1.1

#: LAD-cfd-tmp36, THE ASKED COUNT IS KEPT SPOT BY SPOT: on a wrapped wall a column holds no layer only where its first
#: would be under KEEP_COUNT_MIN_SCALE of the planned one (a gap, a sharp inside corner, a column the checks took down) -
#: there alone, said with where and how much (first_cells). Its heights follow the one rule of every wall: the asked first
#: layer wherever there is room (CFDREQ-904), growing until a layer is as tall as the first cell on it (FLAT_TOP)
RULE_KEEP_COUNT = "LAD-cfd-tmp36"
KEEP_COUNT_MIN_SCALE = 0.01
#: ...and the bare spots first_cells names (largest first)
BARE_SPOTS_SAID = 5


def node_width(V, T) -> np.ndarray:
    """(nv,) a node's wall width: NODE_WIDTH "mean" the area-weighted mean of its faces' widths (square root of the
    area), else the smallest of them; inf on a node in no face."""
    _nrm, area = _face_normals(np.asarray(V, float), np.asarray(T, np.int64))
    w = np.sqrt(np.maximum(area, 0.0))
    T = np.asarray(T, np.int64)
    if NODE_WIDTH != "mean":
        root = np.full(len(V), np.inf)
        np.minimum.at(root, T.ravel(), np.repeat(w, 3))
        return root
    num, den = (np.bincount(T.ravel(), np.repeat(x, 3), len(V)) for x in (w * area, area))
    return np.where(den > 0, num / np.maximum(den, 1e-300), np.inf)


def fit_growth(V, T, *, first: float, growth: float, n: int) -> tuple[float, dict]:
    """LAD-cfd-tmp35: the growth (asked down to GROWTH_FLOOR, in steps of 0.01) that holds the most layers over the
    wall's area under each node's room (LOCAL_PLAN_MARGIN x FLAT_TOP x node_width), the highest such growth on a tie;
    the asked growth when lowering gains nothing. Returns (growth, record)."""
    g0 = float(growth)
    if n < 2 or first <= 0 or g0 <= GROWTH_FLOOR:
        return g0, {}
    V = np.asarray(V, float)
    T = np.asarray(T, np.int64)
    room = LOCAL_PLAN_MARGIN * FLAT_TOP * node_width(V, T)
    _nrm, area = _face_normals(V, T)
    na = np.zeros(len(V))
    np.add.at(na, T.ravel(), np.repeat(area / 3.0, 3))
    ok = np.isfinite(room) & (na > 0)
    room, na = room[ok], na[ok]

    def held(g):
        k = np.arange(n)
        tops = first * g ** k                                  # each layer's own height
        return np.clip(np.searchsorted(tops, room * (1 + 1e-9), side="right"), 1, n)
    best_g, best = g0, float((held(g0) * na).sum())
    g = g0
    while g - 0.01 >= GROWTH_FLOOR - 1e-9:
        g = round(g - 0.01, 4)
        v = float((held(g) * na).sum())
        if v > best * (1 + 1e-9):
            best_g, best = g, v
    tot = float(na.sum()) or 1.0
    k0, k1 = held(g0), held(best_g)
    return best_g, {"rule": RULE_LOCAL_COUNT, "asked": g0, "used": best_g,
                    "mean_layers_asked_growth": round(float((k0 * na).sum()) / tot, 3),
                    "mean_layers_used_growth": round(float((k1 * na).sum()) / tot, 3),
                    "full_share_used_growth": round(float(na[k1 >= n].sum()) / tot, 4)}


def first_cells(stack: LayerStack, first: float) -> dict:
    """CFDREQ-56, WHAT THE WALL GOT: the first-cell height on the layered wall (by wall area, mm) against the one asked
    (`first`), and the share of the wall at the asked height (within 1%) and at half of it or more."""
    V, T = stack.V, stack.T
    _nrm, area = _face_normals(V, T)
    # CFDREQ-904: each node's own first layer (kept at the plan on a lowered column), over the one asked
    f_node = stack.heights(np.arange(len(V)))[:, 1] if stack.n else np.zeros(len(V))
    tri_s = (f_node[T].mean(axis=1) / max(float(stack.H[1]), 1e-300)) if len(T) and stack.n else np.zeros(len(T))
    h = tri_s * float(first)
    tot = max(float(area.sum()), 1e-300)
    lay = tri_s > 0
    out = {"rule": RULE_LOCAL_PLAN, "asked_mm": float(first),
           "area_at_ask_share": round(float(area[tri_s >= 0.99].sum() / tot), 4),
           "area_half_ask_share": round(float(area[tri_s >= 0.5].sum() / tot), 4),
           "area_layered_share": round(float(area[lay].sum() / tot), 4)}
    if lay.any():
        o = np.argsort(h[lay])
        c = np.cumsum(area[lay][o]) / float(area[lay].sum())
        for q in (10, 50, 90):
            out[f"first_p{q}_mm"] = round(float(h[lay][o][min(int(np.searchsorted(c, q / 100.0)), len(o) - 1)]), 6)
    if stack.n and len(T):
        # LAD-cfd-tmp40: the stack's whole height as built against the planned one - over the whole wall (a bare
        # triangle stands 0 tall): the middle value by area and the share with at least half the planned height
        top = stack.heights(np.arange(len(V)))[:, -1] * (stack.s > 0)
        tt = np.where(stack.layered, top[T].mean(axis=1), 0.0)
        planned = float(stack.H[-1])
        o = np.argsort(tt)
        c = np.cumsum(area[o]) / tot
        out["stack_planned_mm"] = round(planned, 6)
        out["stack_built_p50_mm"] = round(float(tt[o][min(int(np.searchsorted(c, 0.5)), len(o) - 1)]), 6)
        out["stack_half_height_share"] = round(float(area[tt >= 0.5 * planned * (1 - 1e-9)].sum() / tot), 4)
    if stack.n and (stack.varied or stack.record.get("keep_count_rule")):
        # LAD-cfd-tmp25: the wall by the layers built on it, spot by spot (a triangle by its fewest-layer corner);
        # LAD-cfd-tmp36: on a count-kept stack every layered spot holds them all - the rest is where none fits
        kt = np.where(stack.layered, stack.counts()[T].min(axis=1), 0)
        out["layers_asked"] = int(stack.n)
        out["by_count"] = {int(k): round(float(area[kt == k].sum() / tot), 4) for k in range(stack.n + 1)
                           if (kt == k).any()}
        if stack.record.get("keep_count_rule"):
            out["keep_count_rule"] = RULE_KEEP_COUNT
            out["bare_spots"] = bare_spots(V, T, kt == 0, area)
    return out


def bare_spots(V, T, bare: np.ndarray, area: np.ndarray | None = None, most: int = BARE_SPOTS_SAID) -> dict:
    """LAD-cfd-tmp36: where the wall holds no layer - its triangles `bare` grouped by shared edges: {count, share of the
    wall's area, the largest `most` spots (centre in mm, share of the wall)}."""
    V = np.asarray(V, float)
    T = np.asarray(T, np.int64)
    bare = np.asarray(bare, bool)
    if area is None:
        _nrm, area = _face_normals(V, T)
    tot = max(float(np.sum(area)), 1e-300)
    idx = np.flatnonzero(bare)
    out = {"count": 0, "area_share": round(float(area[idx].sum() / tot), 4), "largest": []}
    if not len(idx):
        return out
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    t1, t2, _e1, _e2 = net_of(T, len(V)).pairs
    both = bare[t1] & bare[t2]
    pos = np.full(len(T), -1, np.int64)
    pos[idx] = np.arange(len(idx))
    a, b = pos[t1[both]], pos[t2[both]]
    g = coo_matrix((np.ones(len(a)), (a, b)), shape=(len(idx), len(idx)))
    ncomp, lab = connected_components(g, directed=False)
    ar = np.bincount(lab, weights=area[idx], minlength=ncomp)
    cen = np.zeros((ncomp, 3))
    c_t = V[T[idx]].mean(axis=1)
    for k in range(3):
        cen[:, k] = np.bincount(lab, weights=c_t[:, k] * area[idx], minlength=ncomp) / np.maximum(ar, 1e-300)
    order = np.lexsort((cen[:, 2], cen[:, 1], cen[:, 0], -ar))[:int(most)]
    out["count"] = int(ncomp)
    out["largest"] = [{"at_mm": [round(float(x), 1) for x in cen[i]], "area_share": round(float(ar[i] / tot), 5)}
                      for i in order]
    return out


#: why a column has a thinner first layer than asked: the rule that first took it under its count of first layers
SHORT_WHY = ("", "corner", "facing", "beside", "top", "lean", "cross", "bare")


class _Short:
    """WHERE AND WHY THE FIRST LAYER IS THINNER THAN ASKED: after each rule that lowers columns, the ones it took under
    their count of first layers (`even`, the scale where a column is n first layers) are noted with that rule."""

    def __init__(self, nv: int, even):
        self.under = np.broadcast_to(np.asarray(even, dtype=float), (nv,)) * FIRST_SHORT
        self.why = np.zeros(nv, np.int8)

    def note(self, s: np.ndarray, why: str) -> None:
        self.why[(self.why == 0) & (s < self.under)] = SHORT_WHY.index(why)

    def say(self, stack: LayerStack, first: np.ndarray, area: np.ndarray) -> dict:
        """{asked_mm, wall_share (of the wall, by area, with a thinner first layer), by: [{why, wall_share, first_mm (its
        middle), least_mm, at_mm (where the least is)}], most first}: a wall triangle by its corners' mean, its reason
        its lowest corner's. `first`: the first layer asked per node (mm)."""
        T = stack.T
        got = stack.heights(np.arange(len(stack.V)))[:, 1]
        ask = first[T].mean(axis=1)
        tri = np.where(stack.layered, got[T].mean(axis=1), 0.0)
        low = stack.layered & (tri < FIRST_SHORT * ask)
        tot = max(float(area.sum()), 1e-300)
        share = np.where(first > 0, got / np.where(first > 0, first, 1.0), 1.0)
        corner = T[np.arange(len(T)), np.argmin(share[T], axis=1)]
        why = np.where(stack.s[corner] > 0, self.why[corner], SHORT_WHY.index("bare"))
        why = np.where(why == 0, SHORT_WHY.index("beside"), why)
        by = []
        for w in np.unique(why[low]):
            k = np.flatnonzero(low & (why == w))
            o = k[np.argsort(tri[k])]
            c = np.cumsum(area[o])
            i = int(o[0])
            by.append({"why": SHORT_WHY[int(w)], "wall_share": round(float(c[-1]) / tot, 4),
                       "first_mm": round(float(tri[o[min(int(np.searchsorted(c, 0.5 * c[-1])), len(o) - 1)]]), 5),
                       "least_mm": round(float(tri[i]), 5),
                       "at_mm": [round(float(v), 3) for v in stack.V[T[i]].mean(axis=0)]})
        return {"asked_mm": round(float(stack.H[1]), 6), "wall_share": round(float(area[low].sum()) / tot, 4),
                "by": sorted(by, key=lambda r: -r["wall_share"])}


def _room_limits(V, T, D, E, total: float, rec: dict, *, gap_wall=None, floor=None,
                 kept_meets=(), short: _Short | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(scale per node, slot-cut nodes, the gap that cut them): the stack held by its room alone - where two nodes'
    directions converge (CONVERGE_SHARE), where a ray meets the wall again or the floor (GAP_SHARE, the slot rule)
    and across a meet's rim. Every later rule only lowers these. D as built (upright_length): the room along a leaning
    column is measured along it."""
    s = np.ones(len(V))
    slot_cut = np.zeros(len(V), bool)               # LAD-cfd-26 bound tighter than GAP_SHARE here
    slot_gap = np.full(len(V), np.inf)
    if total <= 0:
        return s, slot_cut, slot_gap
    d = V[E[:, 1]] - V[E[:, 0]]
    dn = D[E[:, 1]] - D[E[:, 0]]
    dd = np.einsum("ij,ij->i", d, dn)
    l2 = np.einsum("ij,ij->i", d, d)
    tstar = np.where(dd < 0, -l2 / np.where(dd < 0, dd, -1.0), np.inf)
    lim = np.minimum(1.0, CONVERGE_SHARE * tstar / total)
    np.minimum.at(s, E[:, 0], lim)
    np.minimum.at(s, E[:, 1], lim)
    if short is not None:
        short.note(s, "corner")
    edge = _node_edge(V, E)
    long = np.maximum(np.linalg.norm(D, axis=1), 1e-300)
    D = D / long[:, None]
    tall = total * long                            # the stack's own length along each column
    most = float(tall.max())
    # the rays reach as far as a slot can bind: two stacks and the core
    reach = 3.0 * most if SLOT_CORE is None else max(3.0 * most, 2.0 * most + SLOT_CORE * float(edge.max()))
    gap = net_of(T, len(V)).once("gap", lambda: _gap_limits(V, T, D, reach, gap_wall), V, D, reach, gap_wall)
    gaps = [(gap, 2.0)]
    if floor is not None:
        # the floor has no layers of its own: the core is what this stack leaves
        gaps.append((_floor_gap(V, D, floor), 1.0))
    for g_, sides in gaps:
        hs = _slot_height(g_, edge, sides)
        cut = hs < np.minimum(GAP_SHARE * g_, tall) - 1e-12
        slot_cut |= cut
        slot_gap = np.where(cut, np.minimum(slot_gap, g_), slot_gap)
        s = np.minimum(s, hs / tall)
    for m in kept_meets or ():
        # the room across the rim, in the plane: the slot rule on the rim's own polygon (stacks on both sides)
        room = _meet_room(V, D, m)
        hs = _slot_height(room, edge[m["nodes"]], 2.0)
        s[m["nodes"]] = np.minimum(s[m["nodes"]], hs / tall[m["nodes"]])
        rec["meet_nodes_room_cut"] = rec.get("meet_nodes_room_cut", 0) + int((hs < tall[m["nodes"]]).sum())
    if short is not None:
        short.note(s, "facing")
    rec["nodes_cut_slot_core"] = int(slot_cut.sum())
    return s, slot_cut, slot_gap


#: CFDREQ-64 amended, THE TAPER TO A BARE FACE IS AS SHORT AS THE CELLS LET IT BE (16 Dec): where layers on chosen
#: faces meet a face asked bare, the column on the border stands at STEP_FOOT of its stack (as beside any bare node)
#: and the columns behind it rise from there by at most TAPER_RISE x their distance along the wall to the border - the
#: layer top slopes up at atan(TAPER_RISE) - so the taper is (1 - STEP_FOOT) x stack height / TAPER_RISE long, in as
#: many wall cells as that takes, and the stack stands full, its first layer the asked one, beyond it. The rise is the
#: flatness a stepped-back cell is held to (STEP_BACK_FLAT: a cell's height at most that share of its width), here for the cells
#: of the slope over one wall cell. Measured on the wing groups case (local OpenFOAM 11; worst non-orthogonality /
#: worst skewness / faces skewed past 3): no foot, the slope alone at a rise of 2.5 (68 deg) 67.7 / 3.88 / 1,331 -
#: the full stack leaning over the 90-degree end faces; 0.58 67.4 / 3.70 / 1,406; FLAT_TOP 68.1 / 3.55 / 293; 0.27
#: 67.0 / 2.93 / 0 over a 3.4 mm band. Before, STEP_FOOT then NEIGHBOUR_RATIO (1.5 a node) made a fixed ramp of about
#: 5 wall cells - 7.5 mm on the wing's F1/F4 border, its first layer thinner than asked all along it (66.8 / 2.93 / 0)
RULE_TAPER = "CFDREQ-64"
TAPER_RISE = STEP_BACK_FLAT


def taper_caps(V: np.ndarray, E: np.ndarray, s: np.ndarray, tops: np.ndarray, free: np.ndarray,
               rec: dict | None = None, rise: float | None = None, cols: OwnColumns | None = None) -> tuple[np.ndarray, np.ndarray]:
    """RULE_TAPER: (the scales `s` capped, the columns capped). A column beside a `free` (bare) node stands at most
    STEP_FOOT of its full top (`tops` is its top at scale s, mm); one behind it at most that plus `rise` (TAPER_RISE)
    x its distance along the wall to the nearest such border column; s is lowered in proportion (the column's own
    levels at a lower scale; `cols`: at the scale that brings its own top down to it). Recorded: the rise, its angle and
    the columns capped."""
    s = np.asarray(s, dtype=float).copy()
    r = TAPER_RISE if rise is None else float(rise)
    free = np.asarray(free, dtype=bool)
    live = s > 0
    line = np.zeros(len(s), bool)
    if len(E):
        f0, f1 = free[E[:, 0]], free[E[:, 1]]
        line[E[f0 & live[E[:, 1]], 1]] = True
        line[E[f1 & live[E[:, 0]], 0]] = True
    d = wall_distance(V, E, line)
    tops = np.asarray(tops, dtype=float)
    full = np.where(live, tops / np.maximum(s, 1e-300) if cols is None else cols.top(1.0), 0.0)
    allow = STEP_FOOT * full + r * d
    over = live & np.isfinite(d) & (tops > allow * (1.0 + 1e-9))
    s[over] = (allow / np.maximum(full, 1e-300) if cols is None else cols.under(np.where(over, allow, 0.0)))[over]
    if rec is not None:
        rec.update(taper_rule=RULE_TAPER, taper_rise=float(r), taper_slope_deg=round(float(np.degrees(np.arctan(r))), 2),
                   taper_foot=float(STEP_FOOT), taper_columns_capped=int(over.sum()),
                   taper_border_columns=int(line.sum()))
    return s, over


def build(V, T, *, first: float, growth: float, n: int, rec: dict | None = None,
          gap_wall=None, floor: tuple[int, float, int] | None = None, bare_nodes=None,
          plan_scale=None, closing=None, meets=None, stepped: bool = False, keep_count: bool = False,
          asked: int | None = None, own=None, taper_to=None, counts=None) -> LayerStack:
    """The stack on a closed wall (V, T facing into the fluid; millimetres). `gap_wall` (V, T): the surface the gap rays
    meet, when it is not the wall itself. `floor` (axis, place, +1 or -1 as the fluid is on the floor's + or - side):
    a body on the ground, its wall open where it meets the floor - the nodes on the floor get no layers (the stack
    tapers down to them as to a sharp edge) and the gap rays meet the floor as they meet the wall. `bare_nodes` (bool
    per wall node): any other nodes with no layers, the stack tapering to them the same way (an internal wall's rims,
    where staged caps close the filler surface; a wrapped wall's spots under checkMesh's bad cells, LAD-cfd-30). None:
    unchanged. `plan_scale` (float per wall node, 0..1): the stack's plan at each node as a share of the asked one
    (groups of faces: bodyfit_mesh.group_layers) - a cap on the node's scale before every other rule; None: the asked
    stack everywhere. `closing` (points, triangles): the triangles that close the filler surface beyond the stack (an
    internal wall's opening caps), a corner under len(V) the wall node, one at or past it `points[i - len(V)]`; the
    filler surface may not cross them either (LAD-cfd-25: 157383, 157702 - a wall meeting its opening almost along it
    lifts the layer top through the cap and no filler could fill). `meets` [{"nodes": wall node ids on the wall's
    open rim in a plane, "normal": the plane's normal out of the fluid, "origin": a point of it, "lid": the surface there
    when it is not that plane (lid_surface.Lid)}]: THE STACK MEETS THAT PLANE (MEET_THROUGH_SHARE's rule above) - those nodes keep their stack, turned into the plane; the stack's
    `meet_rings()` are the loops the caller closes inside. A meet whose rim is not simple loops is dropped (its nodes
    bare, as `bare_nodes`). None: unchanged. `stepped` (LAD-cfd-tmp25, a wrapped wall): each column holds the whole
    asked layers that fit it, at their asked heights (RULE_STEPPED) - not every height scaled. `keep_count`
    (LAD-cfd-tmp36, a wrapped wall): a column holds no layer only under KEEP_COUNT_MIN_SCALE of the stack (else
    MIN_SCALE). `asked` (LAY-tmp1): the count asked when the caller builds fewer (`n`, e.g. after a memory fit) - the
    layers are said against it (layers_said); None: `n` is the count asked. `own`
    ((nv, 2), CFDREQ-64): each node's group first layer (mm) and growth, its column that stack cut at its count
    (own_heights); None: the planned stack everywhere. `taper_to` (bool per node, CFDREQ-64): bare nodes the stack
    comes down to by its slope alone (taper_caps), as short as TAPER_RISE lets it, not by STEP_FOOT's ramp; None:
    every bare node as above. `counts` (int per node): the layers ASKED at each node where the faces ask different numbers.
    A column holds that many, stepped down a layer at a time only beside a node asked for fewer; no height rule takes one
    away (22 Dec: a bracket asked for 4, 2 and none got 1 to 3 on the faces of 4), they lower its heights as with one count."""
    rec = {} if rec is None else rec
    V = np.asarray(V, dtype=float)
    T = np.asarray(T, dtype=np.int64)
    H = stack_heights(first, growth, n)
    total = float(H[-1])
    stepped = bool(stepped) and n >= 2
    keep_count = bool(keep_count) and not stepped
    # a stepped stack's one thin layer may come down to ms of ONE asked layer, as a one-layer stack's does
    ms = MIN_SCALE * float(H[1]) / max(total, 1e-300) if stepped else MIN_SCALE
    if stepped:
        rec["stepped_rule"] = RULE_STEPPED
    if keep_count:
        # LAD-cfd-tmp36: the count kept - down to KEEP_COUNT_MIN_SCALE of the stack before none
        ms = KEEP_COUNT_MIN_SCALE
        rec["keep_count_rule"] = RULE_KEEP_COUNT
    # CFDREQ-904: a lowered column keeps its first layer (a stepped one holds whole asked layers)
    table = None if stepped else profile_table(H)
    even = n * float(H[1]) / max(total, 1e-300) if n else 1.0
    firsts = np.full(len(V), float(H[1]) if n else 0.0)
    if own is not None and n:
        f_, g_ = np.asarray(own, dtype=float).reshape(-1, 2).T
        g_ = np.maximum(g_, 1.0)
        tot_ = np.where(g_ - 1.0 > 1e-12, (g_ ** n - 1.0) / np.where(g_ - 1.0 > 1e-12, g_ - 1.0, 1.0), float(n))
        even = np.where(f_ > 0, n / tot_, even)         # type: ignore[assignment]
        firsts = np.where(f_ > 0, f_, firsts)
    net = net_of(T, len(V))
    most = cols = None
    if counts is not None and n:
        most = np.clip(np.asarray(counts, dtype=np.int64).reshape(-1), 0, n)
        most = graded_counts(most, net.edges[(most[net.edges] > 0).all(axis=1)], n)
    if n and not stepped and (own is not None or most is not None):
        cols = OwnColumns(H, np.zeros((len(V), 2)) if own is None else np.asarray(own, dtype=float).reshape(-1, 2), most)

    def looked() -> tuple[np.ndarray, np.ndarray, dict]:
        said: dict = {}
        return (*directions(V, T, said), said)
    D, visible, seen = net.once("directions", looked, V)
    D = D.copy()
    rec.update(seen)
    E = net.edges
    kept_meets: list[dict] = []
    meet_bare = np.zeros(len(V), bool)
    if meets:
        # the rim nodes' directions turned into their plane; judged by the cone on the turned direction
        fn_, _a = _face_normals(V, T)
        fh = fn_ / np.maximum(np.linalg.norm(fn_, axis=1)[:, None], 1e-300)
        on = np.zeros(len(V), bool)
        for m in meets:
            nodes = np.unique(np.asarray(m["nodes"], np.int64))
            try:
                loops = _open_loops(T, nodes)
            except ValueError:
                meet_bare[nodes] = True
                continue
            nn, lid = _plane_frame(m["normal"])[0], m.get("lid")
            d = D[nodes] - (D[nodes] @ nn)[:, None] * nn if lid is None else lid.along(V, D, nodes, total)
            L = np.linalg.norm(d, axis=1)
            good = L > 1e-6
            D[nodes[good]] = d[good] / L[good, None]
            meet_bare[nodes[~good]] = True
            on[nodes] = True
            kept_meets.append({"nodes": nodes, "normal": nn, "origin": np.asarray(m["origin"], float),
                               "loops": loops, "lid": lid})
        dots = np.einsum("tkj,tj->tk", D[T], fh)
        w = np.full(len(V), 2.0)
        for k in range(3):
            np.minimum.at(w, T[:, k], dots[:, k])
        visible = np.where(on, w >= VISIBLE_COS, visible)
        rec["meet_rule"] = RULE_MEET
        rec["meet_nodes"] = int(on.sum())
        rec["meet_nodes_out_of_cone"] = int((on & ~visible).sum())
        rec["meets_dropped"] = len(meets) - len(kept_meets)
    # the columns turn over the stack's own height round an edge, a corner or a tight curve, never within one wall cell
    # (a rim's columns stay in their plane; a node with no stack turns nothing)
    none = ~visible | meet_bare
    if bare_nodes is not None:
        none |= np.asarray(bare_nodes, dtype=bool)
    if floor is not None:
        none |= _on_floor(V, floor)
    held = np.zeros(len(V), bool)
    for m in kept_meets:
        held[m["nodes"]] = True
        none[m["nodes"]] = False
    none |= ~visible
    if n > 0:
        # the lowest cells (two, so the face between a column's own cells is one of them) at the heights asked
        gr = np.full(len(V), float(growth))
        if own is not None:
            gr = np.where(f_ > 0, g_, gr)
        lv = np.cumsum(firsts[:, None] * gr[:, None] ** np.arange(min(n, 2)), axis=1)
        lv[none] = 0.0
        up = np.hstack([np.zeros((len(V), 1)), lv])

        def settled() -> tuple[np.ndarray, dict]:
            said: dict = {}
            return settle_directions(V, T, D, up, total, hold=held, out=none, rec=said), said
        D, seen = net.once("columns", settled, V, D, up, total, held, none)
        rec.update(seen)
    # (a stepped column holds whole asked layers: only one lower than a layer has a thinner first)
    short = _Short(len(V), float(H[1]) / max(total, 1e-300) if stepped and n else even)
    s, slot_cut, slot_gap = _room_limits(V, T, D, E, total, rec, gap_wall=gap_wall, floor=floor,
                                         kept_meets=kept_meets, short=short)
    if cols is not None:
        # (the room there is, for the stack that stands there)
        s = np.where(s > 0, np.where(s >= 1.0, 1.0, cols.under(s * total)), 0.0)
    if plan_scale is not None:
        # CFDREQ-56: the plan that follows the local wall size - a cap before every rule below
        sp = np.clip(np.asarray(plan_scale, dtype=float).reshape(-1), 0.0, 1.0)
        s = np.minimum(s, sp)
        rec["plan_scale_min"] = float(sp.min()) if len(sp) else 1.0
        rec["plan_scale_p50"] = float(np.median(sp)) if len(sp) else 1.0
    if floor is not None:
        on = _on_floor(V, floor)
        rec["nodes_on_ground"] = int(on.sum())
        for m in kept_meets:
            # a floor contact passed as a meet too (the ground's plane): its nodes keep their stack, in the plane
            on[m["nodes"]] = False
        s[on] = 0.0
    if bare_nodes is not None:
        # the caller's own nodes with no layers (an internal wall's rims where its staged caps close it): the stack
        # tapers down to them as to a sharp edge
        bare = np.asarray(bare_nodes, dtype=bool)
        s[bare] = 0.0
        rec["nodes_bare_asked"] = int(bare.sum())
    s[meet_bare] = 0.0
    s[~visible] = 0.0
    s[s < ms] = 0.0
    ratio_edges = None
    if taper_to is not None and n > 0:
        # CFDREQ-64 amended: the stack comes down to these bare faces over its own slope (taper_caps), its foot on the
        # border; the taper's edges are left out of the neighbour rules, so NEIGHBOUR_RATIO never stretches it
        free = np.asarray(taper_to, dtype=bool) & (s <= 0)
        if cols is not None:
            tops = cols.top(s)
        else:
            planned = stepped_heights(H, s) if stepped else scaled_heights(H, s, table)
            tops = (own_heights(H, s, planned, own, stepped) if own is not None else planned)[:, -1]
        s, band = taper_caps(V, E, s, tops, free, rec, cols=cols)
        out = free | band
        E = E[~(out[E[:, 0]] | out[E[:, 1]])]
        ratio_edges = E
        s[s < ms] = 0.0
    ds =(SLOPE_MAX * np.linalg.norm(V[E[:, 1]] - V[E[:, 0]], axis=1) / total) if total > 0 and SLOPE_MAX else None
    s = _ratio_limit(s, E, ds, stepped)
    s[s < ms] = 0.0
    short.note(s, "beside")
    # LAD-cfd-tmp31: the heights the shape rules gave before tmp27 - what a column steps back down to where tmp27's
    # stack breaks the limit
    s, s_plain = in_order(lambda r: _shape_heights(V, T, D, s, H, E, r[0], ds, table, stepped=stepped, ms=ms, even=even,
                                                   plain=r[1], cols=cols), [(rec, False), ({}, True)], piece_bytes=1.0,
                          room_bytes=float("inf"))
    short.note(s, "top")
    forced = np.zeros(len(T), bool)                  # triangles made bare: a stair-step is left there

    def carries(s_):
        return (s_[T] > 0).any(axis=1) & ~forced
    stack = LayerStack(V=V, T=T, D=D, s=s, H=H, layered=carries(s), record=rec, meets=kept_meets or None,
                       table=table, stepped=stepped, cut=most,
                       # CFDREQ-64: each group's column its own stack, cut at its count (own_heights)
                       own=None if own is None else np.asarray(own, dtype=float).reshape(-1, 2),
                       ratio_edges=ratio_edges, bend=_lid_bend(kept_meets, V, D, total) if n else None)
    # every prism checked as it is built; a failing prism's column is lowered (PRISM_CUT), and on the last pass a
    # triangle with a failing prism is bare
    unsound = _PrismCheck()
    for it in range(MAX_REPAIRS):
        if not stack.layered.any() or n == 0:
            break
        bad = unsound(stack)
        rec[f"prisms_failed_pass_{it}"] = len(bad)
        if not len(bad):
            break
        if it == MAX_REPAIRS - 1:
            forced[bad] = True
            stack.layered = carries(stack.s)
            break
        nodes = np.unique(T[bad].ravel())
        stack.s[nodes] *= PRISM_CUT
        stack.s[stack.s < ms] = 0.0
        stack.s = _ratio_limit(stack.s, E, ds, stepped)
        stack.s[stack.s < ms] = 0.0
        if stepped:
            stack.s = stepped_snap(H, stack.s, E)
        stack.layered = carries(stack.s)
    # the faces between layer cells checked as checkMesh will: a face out of square past CELL_ANGLE_MAX lowers the
    # columns of its two cells (down to a collapsed column, whose cells are pyramids and tetrahedra)
    lowered = 0
    faces_now = _FaceCheck()
    sharp_nodes = np.zeros(len(V), bool)
    sharp_edges: list[np.ndarray] = []
    for it in range(CELL_ANGLE_PASSES):
        if n == 0 or not stack.layered.any():
            break
        # cell_angles' faces of the stack and of the stack squashed flat - what the wall's own triangles give (a
        # skewed wall triangle pair is out of square at any height, and no lowering mends it); measured again only
        # next to the columns the last pass changed (_FaceCheck)
        faces_now.update(stack)
        # LAD-cfd-tmp84: an edge too sharp for any stack height - its nodes get no layers, the stack tapers to it
        se = faces_now.sharp_edges()
        fresh = np.unique(se.ravel()) if len(se) else np.zeros(0, dtype=np.int64)
        fresh = fresh[stack.s[fresh] > 0]
        if len(fresh):
            sharp_nodes[fresh] = True
            sharp_edges.append(se)
            stack.s[fresh] = 0.0
            stack.s = _ratio_limit(stack.s, E, ds, stepped)
            stack.s[stack.s < ms] = 0.0
            if stepped:
                stack.s = stepped_snap(H, stack.s, E)
            stack.layered = carries(stack.s)
            faces_now.update(stack)
        # side faces (angle and skewness) and level faces (skewness): brought to an even height across the face
        w, nbad, level_over = faces_now.bad(T)
        # a level face (between two levels of one column) whose columns fan out (a convex edge) tilts more the higher
        # it stands: past LEVEL_ANGLE_MAX and more than the squashed stack's angle, its triangle's columns are lowered
        # alike; measured, kept and re-measured like the other faces (_FaceCheck)
        cols, nlvl = faces_now.level_bad(T)
        if it == 0:
            rec["cell_angle_level_faces_over"] = level_over
        rec[f"cell_angle_bad_pass_{it}"] = nbad
        rec[f"cell_angle_level_bad_pass_{it}"] = nlvl
        if not nbad and not nlvl:
            break
        before = stack.s.copy()
        if nlvl:
            stack.s[cols] *= PRISM_CUT
        # the two cells' columns brought towards the lowest of them (an even height across the face is what squares
        # it; lowering every column alike keeps the same shape, only smaller)
        sw = stack.s[w]
        live = sw > 0
        low = np.where(live, sw, np.inf).min(axis=1, keepdims=True)
        target = np.where(live & (sw > low), np.maximum(low, PRISM_CUT * sw), sw)
        np.minimum.at(stack.s, w.ravel(), target.ravel())
        lowered += int((stack.s < before).sum())
        stack.s[stack.s < ms] = 0.0
        stack.s = _ratio_limit(stack.s, E, ds, stepped)
        stack.s[stack.s < ms] = 0.0
        if stepped:
            stack.s = stepped_snap(H, stack.s, E)
        stack.layered = carries(stack.s)
    rec["nodes_lowered_cell_angle"] = int(lowered)
    if sharp_nodes.any():
        _sharp_edge_record(V, np.unique(np.sort(np.vstack(sharp_edges), axis=1), axis=0), sharp_nodes, rec)
    if n > 0:
        _fan_local_undo(stack, s_plain, E, ds, ms, carries, rec, faces_now)
    del faces_now
    stack.bands = step_bands(stack, rec)
    # the filler surface may not cross itself: where it does (two layer tops meeting across a slot, a top through a
    # step), the stack is cut on the triangles involved, and a node cut under ms has no layers
    short.note(stack.s, "lean")
    prev_at: np.ndarray | None = None
    crossing = Crossings()
    for it in range(UNTANGLE_PASSES):
        if not stack.layered.any() or n == 0:
            break
        Pf, F, owners = stack.filler_surface_owned()
        if closing is not None:
            cT = np.asarray(closing[1], dtype=np.int64)
            cT = np.where(cT < len(V), cT, cT - len(V) + len(Pf))
            bad = crossing(np.vstack([Pf, np.asarray(closing[0], float).reshape(-1, 3)]), np.vstack([F, cT]))
            bad = bad[bad < len(F)]                 # a cap is not the stack's: the triangles crossing it are cut
        else:
            bad = crossing(Pf, F)
        rec[f"filler_crossings_pass_{it}"] = int(len(bad))
        through = _through_meets(stack) if kept_meets else np.zeros(0, np.int64)
        if kept_meets:
            rec[f"meet_through_pass_{it}"] = int(len(through))
        if not len(bad) and not len(through):
            break
        # the crossing triangles' corners: when the last cut moved none of them, the crossing is not the stack's (the
        # wall itself, LAD-cfd-tmp8) - cutting the same columns again would only thin the layers round it
        at = np.sort(Pf[F[bad]].reshape(-1, 3).round(9), axis=0)
        if not len(through) and prev_at is not None and at.shape == prev_at.shape and np.array_equal(at, prev_at):
            rec["filler_crossings_not_the_stack"] = int(len(bad))
            break
        prev_at = at
        nodes = np.unique(np.concatenate([stack.T[owners[bad]].ravel(), through]))
        stack.s[nodes] *= UNTANGLE_CUT
        stack.s[stack.s < ms] = 0.0
        stack.s = _ratio_limit(stack.s, E, ds, stepped)
        stack.s[stack.s < ms] = 0.0
        if stepped:
            stack.s = stepped_snap(H, stack.s, E)
        stack.layered = carries(stack.s)
        forced[unsound(stack)] = True
        stack.layered = carries(stack.s)
    # a node left in no layered triangle has no column
    used = np.zeros(len(V), bool)
    used[T[stack.layered].ravel()] = True
    stack.s = np.where(used, stack.s, 0.0)
    _, area = _face_normals(V, T)
    tot = float(area.sum()) or 1.0
    smin = stack.s[T].min(axis=1)
    smax = stack.s[T].max(axis=1)
    rec["wall_bare_share"] = float(area[~stack.layered].sum() / tot)
    rec["wall_collapsed_share"] = float(area[stack.layered & (smin == 0) & (smax > 0)].sum() / tot)
    rec["wall_stepped_share"] = float(area[forced].sum() / tot)
    # LAY-tmp1: the layers are said against the count asked (a hull of 5 Dec: "58.6% full" at the 12 built of 15 asked)
    n_asked = max(int(asked or n), int(n))
    rec["stack_layers_asked"] = n_asked
    rec["stack_layers_built"] = int(n)
    rec["layers_said"] = layers_said(stack, area, n_asked)
    rec["prisms"] = int(stack.prism_live().sum())
    # LAD-cfd-26 for the user and the first-cell judgement: where a slot thinned the layers or left them out, how
    # thin, and the widest gap that did it ("in gaps narrower than about N mm the layers are thinner")
    in_slot = slot_cut[T].any(axis=1)
    live = slot_cut & (stack.s > 0)
    rec["slot_rule"] = RULE_SLOT
    rec["wall_slot_thinned_share"] = float(_node_area(T, area, len(V))[live & (stack.s < FIRST_SHORT)].sum() / tot)
    rec["wall_slot_bare_share"] = float(area[in_slot & (smax == 0)].sum() / tot)
    rec["slot_scale_min"] = float(stack.s[live].min()) if live.any() else None
    rec["slot_first_layer_min_mm"] = (float(stack.heights(np.flatnonzero(live))[:, 1].min())
                                      if live.any() and n else None)
    if n:
        short.note(stack.s, "cross")
        rec["first_short"] = short.say(stack, firsts, area)
        # CFDREQ-904: the wall whose first layer is the planned one (within 1%), every layer there
        f_node = stack.heights(np.arange(len(V)))[:, 1]
        kept = stack.layered & (f_node >= 0.99 * firsts)[T].all(axis=1)
        rec["wall_first_kept_share"] = float(area[kept].sum() / tot)
    rec["slot_gap_max_mm"] = float(slot_gap[slot_cut].max()) if slot_cut.any() else None
    return stack


#: LAY-tmp2, THE STACK SAID ONE WAY, BY COUNT AGAINST THE COUNT ASKED (the census's built_layers definition,
#: LAY-tmp1): per wall triangle, the layers its prisms hold - the fewest of its corners' columns, 0 where it carries
#: none; the share of the wall with at least half the asked count (half rounded up) and with every asked layer.
RULE_LAYERS_SAID = "LAY-tmp2"


def layers_said(stack: LayerStack, area: np.ndarray, asked: int) -> dict:
    """LAY-tmp2: {asked, built (the count the builder was given), median_built (by wall area), half_of_asked,
    covered_share (at least one layer), half_share, full_share, words} - shares of the wall's area, 0..1."""
    n = int(stack.n)
    want = max(int(asked or 0), n)
    area = np.asarray(area, float)
    tot = float(area.sum()) or 1.0
    if n <= 0 or not len(stack.T):
        cnt = np.zeros(len(stack.T), np.int64)
    else:
        cnt = np.where(stack.layered, stack.counts()[stack.T].min(axis=1), 0)
    half = (want + 1) // 2 if want > 0 else 0
    order = np.argsort(cnt, kind="stable")
    acc = np.cumsum(area[order])
    med = int(cnt[order][int(np.searchsorted(acc, 0.5 * acc[-1]))]) if len(acc) and acc[-1] > 0 else 0
    covered = float(area[cnt >= 1].sum() / tot)
    half_share = float(area[cnt >= half].sum() / tot) if want > 0 else 0.0
    full_share = float(area[cnt >= want].sum() / tot) if want > 0 else 0.0
    words = (f"{want} layers asked, {n} built; {100 * half_share:.0f}% of the wall has at least {half}, "
             f"{100 * full_share:.0f}% has all {want}" if want > 0 else "no layers asked")
    if want > 0 and covered < 0.999:
        words += f"; {100 * (1 - covered):.0f}% of the wall has none"
    return {"rule": RULE_LAYERS_SAID, "asked": want, "built": n, "median_built": med, "half_of_asked": half,
            "covered_share": round(covered, 4), "half_share": round(half_share, 4),
            "full_share": round(full_share, 4), "words": words}


def fill_angles(Pall: np.ndarray, tets: np.ndarray, stack: LayerStack | None = None) -> np.ndarray:
    """The out-of-square angle (degrees) of the filler's own faces: every face two of its tetrahedra share (the line
    between their centroids against the face's normal) and, with `stack`, every face a tetrahedron stands on the
    layer top with (against the centre of the top prism under it). `tets` (m, 4) index `Pall`, whose first points are
    the stack's own (`points()`)."""
    tets = np.asarray(tets, dtype=np.int64).reshape(-1, 4)
    if not len(tets):
        return np.zeros(0)
    cen = Pall[tets].mean(axis=1)
    fv = np.concatenate([tets[:, [1, 2, 3]], tets[:, [0, 2, 3]], tets[:, [0, 1, 3]], tets[:, [0, 1, 2]]])
    owner = np.tile(np.arange(len(tets)), 4)
    key = np.sort(fv, axis=1)
    order = row_order(key)
    key, fv, owner = key[order], fv[order], owner[order]
    same = np.zeros(len(key), bool)
    same[:-1] = (key[1:] == key[:-1]).all(axis=1)
    i = np.nonzero(same)[0]
    f = fv[i]
    nrm = np.cross(Pall[f[:, 1]] - Pall[f[:, 0]], Pall[f[:, 2]] - Pall[f[:, 0]])
    out = [_angle(nrm, cen[owner[i + 1]] - cen[owner[i]])]
    if stack is not None and stack.n and stack.layered.any():
        single = np.ones(len(key), bool)
        single[i] = False
        single[i + 1] = False
        ids = stack.column_ids()
        tl = np.where(stack.layered)[0]
        tops = ids[stack.T[tl]][:, :, stack.n]
        P = stack.points()
        pc = 0.5 * (P[tops].mean(axis=1) + P[ids[stack.T[tl]][:, :, stack.n - 1]].mean(axis=1))
        tk = np.sort(tops, axis=1)
        to = row_order(tk)
        tk, pc = tk[to], pc[to]
        sk = key[single]
        # each single face found among the layer tops (sorted rows: a search on the packed key)
        big = np.int64(max(int(Pall.shape[0]), 1))
        pk = (tk[:, 0] * big + tk[:, 1]) * big + tk[:, 2]
        qk = (sk[:, 0] * big + sk[:, 1]) * big + sk[:, 2]
        pos = np.minimum(np.searchsorted(pk, qk), max(len(pk) - 1, 0))
        hit = (pk[pos] == qk) if len(pk) else np.zeros(len(qk), bool)
        fs = fv[single][hit]
        nrm = np.cross(Pall[fs[:, 1]] - Pall[fs[:, 0]], Pall[fs[:, 2]] - Pall[fs[:, 0]])
        out.append(_angle(nrm, cen[owner[single][hit]] - pc[pos[hit]]))
    return np.concatenate(out)


# #
# the stitch: prisms + filler cells -> one polyMesh
# #

def _rows_of(tets, prisms, split: np.ndarray, cells: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(faces (F, 4) padded with -1, owning cell (F,)) of every cell: tets first (cells 0..), then prisms. `split`
    (m, 3) bool: the prism's side on edge (a,b), (b,c), (c,a) is two triangles (a0, b0, b1), (a0, b1, a1). `cells`
    (`LayerStack.step_cells`): prisms grouped into cells, sides skipped and the bands' step triangles instead."""
    nt = len(tets)
    if cells is not None and cells.get("live") is not None and len(prisms):
        # LAD-cfd-tmp25: a stepped stack's levels over its corners' counts are no prism
        lv_ = np.asarray(cells["live"], bool)
        prisms, split = prisms[lv_], split[lv_]
        cells = {**cells, "cell_of": cells["cell_of"][lv_], "skip": cells["skip"][lv_]}
    if cells is not None:
        split = split & ~cells["skip"]
    extra = cells["extra"] if cells is not None else np.zeros((0, 3), dtype=np.int64)
    extra_cell = cells["extra_cell"] if cells is not None else np.zeros(0, dtype=np.int64)
    pc = nt + (np.arange(len(prisms)) if cells is None else cells["cell_of"]) if len(prisms) else np.zeros(0, np.int64)
    it = _index_dtype(tets, prisms, extra, pc)
    sides = []
    if len(prisms):
        for j in range(3):
            sp = split[:, j]
            q = ~sp if cells is None else ~(split[:, j] | cells["skip"][:, j])
            sides.append((sp, q))
    size = 4 * nt + (2 * len(prisms) if len(prisms) else 0) + len(extra)
    size += sum(2 * int(sp.sum()) + int(q.sum()) for sp, q in sides)
    R: np.ndarray = np.full((size, 4), -1, dtype=it)
    O: np.ndarray = np.empty(size, dtype=it)
    at = [0]

    def add(cols, o, sel=None):
        k = len(cols[0]) if sel is None else int(sel.sum())
        if not k:
            return
        s = slice(at[0], at[0] + k)
        for j, col in enumerate(cols):
            R[s, j] = col if sel is None else col[sel]
        O[s] = o if sel is None else o[sel]
        at[0] += k
    for f in ((0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)):
        if nt:
            add([tets[:, j] for j in f], np.arange(nt))
    if len(prisms):
        a, b, c, a1, b1, c1 = (prisms[:, j] for j in range(6))
        add([a, c, b], pc)
        add([a1, b1, c1], pc)
        for (sp, q), (x0, y0, y1, x1) in zip(sides, ((a, b, b1, a1), (b, c, c1, b1), (c, a, a1, c1)), strict=True):
            if sp.any():
                add([x0, y0, y1], pc, sp)
                add([x0, y1, x1], pc, sp)
            if q.any():
                add([x0, y0, y1, x1], pc, q)
    if len(extra):
        add([extra[:, j] for j in range(3)], nt + extra_cell)
    return _without_collapsed(R, O)


def _index_dtype(*arrays) -> type:
    """int32 when every point and cell number fits (half the memory of the stitch's tables), else int64."""
    top = max([int(np.max(a)) for a in arrays if np.size(a)] + [0])
    return np.int32 if top < np.iinfo(np.int32).max - 1 else np.int64


def _without_collapsed(R: np.ndarray, O: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Face rows with a repeated point (a collapsed column's corner) made plain: a quad with one repeat is a
    triangle, a face with fewer than three points is dropped. The rows made plain go after the others, in order."""
    pad = R < 0
    rep_ = np.zeros(len(R), bool)
    for i in range(4):
        for j in range(i + 1, 4):
            rep_ |= (R[:, i] == R[:, j]) & ~pad[:, i] & ~pad[:, j]
    if not rep_.any():
        return R, O
    keep = ~rep_
    Rr, Or = R[rep_], O[rep_]
    # a point is dropped where it is padding or repeats a point before it in the row; the rest keep their order
    drop = Rr < 0
    for j in range(1, 4):
        for i in range(j):
            drop[:, j] |= Rr[:, j] == Rr[:, i]
    place = np.argsort(drop, axis=1, kind="stable")
    fixed = np.take_along_axis(Rr, place, axis=1)
    cnt = (~drop).sum(axis=1)
    fixed[np.arange(4)[None, :] >= cnt[:, None]] = -1
    ok = cnt >= 3
    fixed, Or = fixed[ok], Or[ok]
    # the kept rows moved up in place, a block at a time (a row only ever moves to a lower place), then the plain ones
    w = 0
    for s in range(0, len(R), BLOCK_ROWS):
        kb = np.where(keep[s:s + BLOCK_ROWS])[0] + s
        R[w:w + len(kb)] = R[kb]
        O[w:w + len(kb)] = O[kb]
        w += len(kb)
    R[w:w + len(fixed)] = fixed
    O[w:w + len(fixed)] = Or
    return R[:w + len(fixed)], O[:w + len(fixed)]


def stitch(P, tets, prisms, split: np.ndarray, patch_of, cells: dict | None = None) -> dict:
    """Match every cell face (prisms and the filler's tets over the same points P) into one polyMesh topology:
    {faces (F,4) -1 padded, owner, neighbour (-1 boundary), patch (-1 internal), problems}. `patch_of(rows)` ->
    patch index per boundary face row ((k,4) padded), -1 when a boundary face lies where no patch is."""
    R, O = _rows_of(tets, prisms, split, cells)
    key = R.copy()
    key[key < 0] = np.iinfo(key.dtype).max
    key.sort(axis=1)
    order = row_order(key)
    start = np.ones(len(order), bool)
    for s in range(1, len(order), BLOCK_ROWS):
        e = min(s + BLOCK_ROWS, len(order))
        start[s:e] = np.any(key[order[s:e]] != key[order[s - 1:e - 1]], axis=1)
    del key
    gid = np.cumsum(start) - 1
    size = np.bincount(gid)
    first = order[start]
    gs = size[gid[start]]
    del gid, size
    second = np.where(gs >= 2, order[np.minimum(np.where(start)[0] + 1, len(order) - 1)], -1)
    del order, start
    pair = gs == 2
    a, b = first[pair], second[pair]
    del second
    inside = O[a] == O[b]           # between two levels of one band cell: not a face
    a, b = a[~inside], b[~inside]
    oa, ob = O[a], O[b]
    single = first[gs == 1]
    del first
    # the faces: a shared face as its lower cell has it, then the boundary faces (filled in place, no copies)
    na = len(a)
    faces = np.empty((na + len(single), R.shape[1]), dtype=R.dtype)
    faces[:na] = R[a]
    swap = np.where(oa > ob)[0]
    faces[swap] = R[b[swap]]
    faces[na:] = R[single]
    del R, a, b, swap
    owner = np.concatenate([np.minimum(oa, ob), O[single]])
    neighbour = np.concatenate([np.maximum(oa, ob), np.full(len(single), -1, dtype=O.dtype)])
    del oa, ob
    bpatch = np.asarray(patch_of(faces[na:]), dtype=np.int64)
    patch = np.concatenate([np.full(na, -1), bpatch])
    return {"faces": faces, "owner": owner, "neighbour": neighbour, "patch": patch,
            "problems": {"faces_shared_by_3_or_more": int((gs > 2).sum()),
                         "boundary_faces_off_every_patch": int((bpatch < 0).sum())}}


def _orient(P, faces, owner, cc, inplace: bool = False) -> np.ndarray:
    """faces turned so each normal points out of its owner cell (Newell normal against the owner's centre), a block
    of BLOCK_ROWS faces at a time (`inplace`: in `faces` itself)."""
    W = faces.shape[1]
    out = faces if inplace else faces.copy()

    def turn(s: int) -> None:
        fb = faces[s:s + BLOCK_ROWS].copy() if inplace else faces[s:s + BLOCK_ROWS]
        n = np.zeros((len(fb), 3))
        ln = (fb >= 0).sum(axis=1)
        F = np.where(fb < 0, fb[:, :1], fb)
        for k in range(W):
            p = P[F[:, k]]
            nxt = np.where(((k + 1) < ln)[:, None], P[F[:, (k + 1) % W]], P[F[:, 0]])
            n += np.where((k < ln)[:, None], np.cross(p, nxt), 0.0)
        fc = np.where((fb >= 0)[:, :, None], P[F], 0.0).sum(axis=1) / ln[:, None]
        flip = np.einsum("ij,ij->i", n, fc - cc[owner[s:s + BLOCK_ROWS]]) < 0
        ob = out[s:s + BLOCK_ROWS]
        for L in np.unique(ln[flip]):
            sel = flip & (ln == L)
            ob[sel, :L] = fb[sel][:, L - 1::-1]
    for _ in in_order(turn, range(0, len(faces), BLOCK_ROWS), piece_bytes=FACE_BYTES * BLOCK_ROWS,
                      room_bytes=float("inf")):
        pass
    return out


def _with_hanging(faces: np.ndarray, hanging: dict) -> np.ndarray:
    """faces with the hanging points put on the edges they sit on (u -> v consecutive in a face: the points between)."""
    if not hanging:
        return faces
    ends = np.array(sorted({u for u, _v in hanging}), dtype=np.int64)
    cand = np.where(np.isin(faces, ends).sum(axis=1) >= 2)[0]
    grown: dict = {}
    for i in cand.tolist():
        r = [int(x) for x in faces[i] if x >= 0]
        new = []
        for k, u in enumerate(r):
            new.append(u)
            new += hanging.get((u, r[(k + 1) % len(r)]), [])
        if len(new) > len(r):
            grown[i] = new
    if not grown:
        return faces
    W = max(faces.shape[1], max(len(v) for v in grown.values()))
    out = np.full((len(faces), W), -1, dtype=faces.dtype)
    out[:, :faces.shape[1]] = faces
    for i, r in grown.items():
        out[i, :len(r)] = r
    return out


#: LAD-cfd-906 (placeholder id), ONE FACE BETWEEN TWO MERGED LAYER CELLS. A fan cell (one cell wall
#: to top) or a band cell of the step meets its neighbour through one level face per level - n thin faces stacked up the
#: column. checkMesh reads each by itself: the line between the two cells' centres crosses the column at about half its
#: height, far from the top level's face centre, against that face's own height (a tenth of the column): the Windsor
#: body's fan cells read 7.44 (every one of its 312 faces past 4 was such a face, 1.2 mm columns in ten 0.12 mm levels;
#: kp505 10.27; lab, 3 Dec). Written as the one face they are (the column's points round it, the levels' points on its
#: sides) the face centre is the column's middle. Only where the levels' faces lie within MERGE_PLANE_DEG of one plane.
MERGE_PLANE_DEG = 10.0


def _loop_of(members: list[list[int]]) -> list[int] | None:
    """The one boundary loop of faces (each a point loop, all wound the same way) that tile a strip: their edges with
    the shared ones taken out, chained. None when they do not make one simple loop."""
    out: dict[int, int] = {}
    seen: set[tuple[int, int]] = set()
    for f in members:
        for k, u in enumerate(f):
            v = f[(k + 1) % len(f)]
            if u == v:
                continue
            seen.add((u, v))
    for u, v in seen:
        if (v, u) in seen:
            continue
        if u in out:
            return None
        out[u] = v
    if not out:
        return None
    start = next(iter(out))
    loop = [start]
    while True:
        nxt = out.get(loop[-1])
        if nxt is None:
            return None
        if nxt == start:
            break
        if len(loop) > len(out):
            return None
        loop.append(nxt)
    return loop if len(loop) == len(out) else None


def merge_shared_faces(P, faces: np.ndarray, own: np.ndarray, nei: np.ndarray, first_layer_cell: int,
                       rec: dict | None = None) -> np.ndarray:
    """LAD-cfd-906: per pair of layer cells (both numbered from `first_layer_cell`) that share more than one face, those
    faces as one (written in the first's row; the others' rows emptied to -1, for the caller to drop) when they tile
    one simple loop within MERGE_PLANE_DEG of one plane. `faces` oriented out of their owner. Returns the faces (wider
    when a merged face needs it)."""
    if not len(faces):
        return faces
    inner = np.where((nei >= first_layer_cell) & (own >= first_layer_cell))[0]
    if not len(inner):
        return faces
    key = own[inner].astype(np.int64) * (int(nei.max()) + 1) + nei[inner]
    order = np.argsort(key, kind="stable")
    cut = np.concatenate([[0], np.flatnonzero(np.diff(key[order])) + 1, [len(order)]])
    many = np.flatnonzero(np.diff(cut) > 1)
    groups = [inner[order[a:b]] for a, b in zip(cut[many], cut[many + 1], strict=True)]
    merged: dict[int, list[int]] = {}
    drop: list[int] = []
    cos_min = np.cos(np.radians(MERGE_PLANE_DEG))
    for g in groups:
        members = [[int(x) for x in faces[i] if x >= 0] for i in g]
        nrm = np.asarray([0.5 * np.cross(P[f], np.roll(P[f], -1, axis=0)).sum(axis=0) for f in members])
        tot = nrm.sum(axis=0)
        lt = float(np.linalg.norm(tot))
        ln = np.linalg.norm(nrm, axis=1)
        live = ln > 1e-12 * max(lt, 1e-300)
        if lt <= 0 or (nrm[live] @ tot < cos_min * ln[live] * lt).any():
            continue
        loop = _loop_of(members)
        if loop is None or len(set(loop)) != len(loop):
            continue
        merged[int(g[0])] = loop
        drop += [int(i) for i in g[1:]]
    if rec is not None:
        rec["merged_shared_faces"] = {"rule": "LAD-cfd-906", "groups": len(merged), "faces_merged": len(merged) + len(drop)}
    if not merged:
        return faces
    W = max(faces.shape[1], max(len(v) for v in merged.values()))
    out = faces if W == faces.shape[1] else np.full((len(faces), W), -1, dtype=faces.dtype)
    if out is not faces:
        out[:, :faces.shape[1]] = faces
    for i, r in merged.items():
        out[i, :] = -1
        out[i, :len(r)] = r
    out[np.asarray(drop, dtype=np.int64)] = -1
    return out


def write_layer_cells(polymesh_dir, *, first: int, count: int, samples: dict) -> None:
    """LAD-cfd-tmp38: the extrusion's own record of its layer cells beside the polyMesh (layer_census.LAYER_CELLS_FILE):
    cells first .. first + count - 1, and a few of them by the mean of their corners (metres), so a census on a mesh
    renumbered or rebuilt since can tell the record no longer fits it."""
    import json

    from meshpipeline.engines.layer_census import LAYER_CELLS_FILE
    Path(polymesh_dir, LAYER_CELLS_FILE).write_text(json.dumps(
        {"rule": "LAD-cfd-tmp38", "first": int(first), "count": int(count),
         "samples": {str(k): [float(x) for x in v] for k, v in samples.items()}}))


def write_polymesh(out_dir, P, tets, prisms, split: np.ndarray, patch_of, patch_names: list[str],
                   patch_types: list[str], scale: float = 1e-3, cells: dict | None = None) -> dict:
    """Stitch tets (k,4) and prisms (m,6) over points P (millimetres) into an OpenFOAM polyMesh in `out_dir`, in metres
    (`scale`): as text, or as raw numbers when it is the band the cubes are sewn to next (one of its patches is the join).
    `cells` (`LayerStack.step_cells`) bands the step. Returns the counts and the stitch's problems."""
    from meshpipeline.engines import foam_write
    from meshpipeline.engines.bodyfit.hexcore import JOIN_BAND
    tets = np.asarray(tets, dtype=np.int64).reshape(-1, 4)
    prisms = np.asarray(prisms, dtype=np.int64).reshape(-1, 6)
    split = np.asarray(split, dtype=bool).reshape(-1, 3)
    if cells is not None and cells.get("live") is not None and len(prisms):
        # LAD-cfd-tmp25: a stepped stack's levels over its corners' counts are no prism
        lv_ = np.asarray(cells["live"], bool)
        prisms, split = prisms[lv_], split[lv_]
        cells = {**cells, "cell_of": cells["cell_of"][lv_], "skip": cells["skip"][lv_], "live": None}
    S = stitch(P, tets, prisms, split, patch_of, cells)
    cell_of = np.arange(len(prisms)) if cells is None else cells["cell_of"]
    npc = int(cell_of.max()) + 1 if len(prisms) else 0
    ncell = len(tets) + npc
    cc = np.zeros((ncell, 3))
    for s in range(0, len(tets), BLOCK_ROWS):
        e = min(s + BLOCK_ROWS, len(tets))
        cc[s:e] = P[tets[s:e]].mean(axis=1)
    if len(prisms):
        acc = np.zeros((npc, 3))
        for s in range(0, len(prisms), BLOCK_ROWS):
            np.add.at(acc, cell_of[s:s + BLOCK_ROWS], P[prisms[s:s + BLOCK_ROWS]].mean(axis=1))
        cc[len(tets):] = acc / np.bincount(cell_of, minlength=npc)[:, None]
        del acc
    faces = _orient(P, S.pop("faces"), S["owner"], cc, inplace=True)
    del cc
    faces = _with_hanging(faces, {} if cells is None else cells["hanging"])
    own, nei, patch = S["owner"], S["neighbour"], S["patch"]
    merge_rec: dict = {}
    if cells is not None:
        # LAD-cfd-906: the level faces between two merged layer cells (fans, the step's bands) as one face
        faces = merge_shared_faces(P, faces, own, nei, len(tets), merge_rec)
        gone = faces[:, 0] < 0
        if gone.any():
            faces, own, nei, patch = faces[~gone], own[~gone], nei[~gone], patch[~gone]
    internal = np.where(nei >= 0)[0]
    internal = internal[row_order(np.column_stack([own[internal], nei[internal]]))]
    bnd = [np.where((nei < 0) & (patch == p))[0] for p in range(len(patch_names))]
    order = np.concatenate([internal, *bnd])
    out = Path(out_dir)
    # (a face's corners stand first in its row, the rest of the row is -1)
    sizes = np.empty(len(order), np.int8)
    flat = []
    for s in range(0, len(order), BLOCK_ROWS):
        fs = faces[order[s:s + BLOCK_ROWS]]
        has = fs >= 0
        sizes[s:s + len(fs)] = has.sum(axis=1)
        flat.append(fs[has].astype(np.int32, copy=False))
    del faces
    patches, start = [], len(internal)
    for name, typ, idx in zip(patch_names, patch_types, bnd, strict=True):
        patches.append({"name": name, "type": typ, "startFace": start, "nFaces": len(idx)})
        start += len(idx)
    foam_write.write(out, {"points": P * scale, "verts": np.concatenate(flat) if flat else np.zeros(0, np.int32),
                           "size": sizes, "owner": own[order], "neighbour": nei[internal], "n_cells": ncell,
                           "patches": patches}, raw=JOIN_BAND in patch_names)
    if npc:
        # LAD-cfd-tmp38: the layer cells as this extrusion numbered them, for the census to count by (layer_census)
        write_layer_cells(out, first=len(tets), count=npc, samples={
            int(len(tets) + c): (P[np.unique(prisms[cell_of == c].ravel())].mean(axis=0) * scale).tolist()
            for c in sorted({0, npc // 2, npc - 1})})
    return {"cells": int(ncell), "tets": int(len(tets)), "prisms": int(len(prisms)), "layer_cells": int(npc),
            "faces": int(len(order)),
            "internal_faces": int(len(internal)), "points": int(len(P)), **S["problems"],
            **({"merged_shared_faces": merge_rec["merged_shared_faces"]} if merge_rec else {})}


__all__ = ["LayerStack", "RULE", "RULE_LOCAL_PLAN", "RULE_MEET", "build", "cell_angles", "crossing_triangles",
           "fill_angles", "first_cells", "stack_heights", "step_bands", "stitch", "taper_caps",
           "own_heights", "wall_distance",
           "write_polymesh"]
