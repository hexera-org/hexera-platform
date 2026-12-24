# Responsibility: Whether a finished thin mesh is the CAD's metal: at every element the wall it carries and where that wall lies,
#                 against the wall the CAD has at that place; and what all elements weigh against what the CAD weighs.
# Boundaries: reads the solver file a user gets (never the mesher's own record of it) and the CAD's solids. It measures and names
#             places; it changes nothing and calls no mesh good.
# Collaborates with: engineer/routes/sheet_fea.py (runs it on every build and puts it on the mesh's facts), engineer/cad_gap.py (the
#                    same question for a mesh with a boundary, and the form of a fault), engines/shell_writers.py (reads the file).
"""THE METAL OF A THIN MESH.

A thin mesh stands on the middle of the walls, so its distance to the CAD's faces says nothing. What it stands for is each
element's area times the wall it carries, on both sides of that wall's own middle. That is looked at from the element itself: from
its middle straight up and straight down to where the CAD's metal ends. The two lengths together are the wall there, and half their
difference is how far the middle is off.

Where another wall stands on it the way up goes on through that wall. That is the joint, not another thickness: the elements at a line
where walls meet may read thicker, never thinner. A place counts when it is wider than its own wall; a narrower one is the edge of a
hole or the foot of a fillet. How far two lengths may be apart comes from the file and the part: the turn between an element and the
ones beside it (a flat element misses that much of a curve) and how closely the CAD's curved faces were drawn."""
from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

#: how closely the CAD's faces are drawn for this, in shares of the thinnest wall
DRAWN = 0.02
#: a turn between two elements past this (radians) is a corner of the part, not a curve
CORNER = 0.6
#: the file's lengths and the reading's hold about this share of a wall
KNOWN = 1e-3
#: places named, the largest area first
MOST = 6
THINNER = "the mesh's wall is thicker than the CAD's there"
THICKER = "the mesh's wall is thinner than the CAD's there"
ASIDE = "the wall lies beside where the CAD has it"
EMPTY = "elements stand where the CAD has no metal"
BARE = "metal of the CAD no element stands for"
LOOSE = "another wall stands here and shares no node with this one"
AIR = "faces of its CAD stand in the air with no metal behind them, so its volume is no measure"
HEAVY = "the elements carry more metal than the CAD has: they reach past the end of a wall"
_WHAT = {1: EMPTY, 2: THINNER, 3: THICKER, 4: ASIDE}


class _Body:
    """One solid of the CAD: its volume, its faces as triangles facing outward, and which of them are curved."""

    def __init__(self, solid, defl: float):
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.GeomAbs import GeomAbs_Plane

        from meshpipeline.cad import midsurface as ms
        from meshpipeline.cad.fea_features import Surface, _Rays

        BRepMesh_IncrementalMesh(solid, defl, False, 0.1, False)
        X, T, label, curved, n = [], [], [], [], 0
        for k, face in enumerate(ms._faces(solid)):
            x, t = _drawn(face)
            curved.append(BRepAdaptor_Surface(face, True).GetType() != GeomAbs_Plane)
            X.append(x)
            T.append(t + n)
            label.append(np.full(len(t), k))
            n += len(x)
        self.surface = Surface(np.vstack(X), np.vstack(T), np.concatenate(label), [str(k) for k in range(len(X))])
        self.curved = np.asarray(curved, bool)
        self.rays = _Rays(self.surface, 1e-9)

    def metal(self, p: np.ndarray) -> bool:
        """Whether the point lies in the solid's metal: a line from it crosses the surface an odd number of times, whichever way the
        faces are turned."""
        t = self.surface.xyz[self.surface.tris] - p
        way = np.array([0.5257311121, 0.6180339887, 0.5846102131])      # (along no axis and no plane a part is drawn in)
        side = [np.einsum("ij,j->i", np.cross(t[:, k], t[:, (k + 1) % 3]), way) for k in range(3)]
        through = ((side[0] > 0) & (side[1] > 0) & (side[2] > 0)) | ((side[0] < 0) & (side[1] < 0) & (side[2] < 0))
        out_of_it = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])[through]
        far = np.einsum("ij,ij->i", t[through, 0], out_of_it) / np.einsum("ij,j->i", out_of_it, way)
        return bool(int((far > 0).sum()) % 2)

    def way(self, at: np.ndarray, along: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """How far the metal goes on from each point along its direction (nan: the point is not in it), and whether it ends at a
        curved face."""
        d, cell = self.rays.hits(at, along, 1.01 * self.surface.diag)
        met = cell >= 0
        out = np.zeros(len(at), bool)
        out[met] = np.einsum("ij,ij->i", self.surface.normals[cell[met]], along[met]) > 0.0
        round_ = np.zeros(len(at), bool)
        round_[met] = self.curved[self.surface.label[cell[met]]]
        return np.where(out, d, np.nan), round_


def _drawn(face) -> tuple[np.ndarray, np.ndarray]:
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location

    loc = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, loc)
    if tri is None:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    move = loc.Transformation()
    pts = [tri.Node(i).Transformed(move) for i in range(1, tri.NbNodes() + 1)]
    t = np.array([tri.Triangle(i).Get() for i in range(1, tri.NbTriangles() + 1)], np.int64).reshape(-1, 3) - 1
    return np.array([(p.X(), p.Y(), p.Z()) for p in pts], float), t[:, ::-1] if face.Orientation() == TopAbs_REVERSED else t


class _Sheet:
    """The solver file's elements in millimetres: where each is, which way it faces, its area, the wall it carries and that wall's
    own middle."""

    def __init__(self, back, scale: float):
        self.ids = sorted(back.elements)
        row = {n: k for k, n in enumerate(back.nodes)}
        X = scale * np.array(list(back.nodes.values()), float)
        conn = [[row[n] for n in back.elements[e]] for e in self.ids]
        four = np.array([(c + c[2:3])[:4] if len(c) == 4 else [*c, c[2]] for c in conn], np.int64)
        self.X, self.four = X, four
        turn = np.cross(X[four[:, 2]] - X[four[:, 0]], X[four[:, 3]] - X[four[:, 1]])
        twice = np.linalg.norm(turn, axis=1)
        self.area, self.normal = 0.5 * twice, turn / np.maximum(twice, 1e-300)[:, None]
        self.centre = np.array([X[c].mean(axis=0) for c in conn])
        self.wall = scale * np.array([float(np.mean(back.corner[e])) if e in back.corner else back.walls[back.prop[e]] for e in self.ids])
        self.middle = self.centre + (scale * np.array([back.zoffs.get(e, 0.0) for e in self.ids]))[:, None] * self.normal
        ends = np.array([(e, *sorted((a, b))) for e, c in enumerate(conn) for a, b in zip(c, c[1:] + c[:1], strict=True)], np.int64)
        edge, self.edge_of, many = np.unique(ends[:, 1:], axis=0, return_inverse=True, return_counts=True)
        self.edge_of = self.edge_of.reshape(-1)
        self.at_edge, self.many = ends[:, 0], many
        self.length = np.linalg.norm(X[edge[:, 0]] - X[edge[:, 1]], axis=1)
        self.edge_mid = 0.5 * (X[edge[:, 0]] + X[edge[:, 1]])
        self.along = (X[edge[:, 1]] - X[edge[:, 0]]) / np.maximum(self.length, 1e-300)[:, None]
        order = np.argsort(self.edge_of, kind="stable")
        first = np.searchsorted(self.edge_of[order], np.flatnonzero(many == 2))
        self.pairs = self.at_edge[order][np.stack([first, first + 1], axis=1)] if len(first) else np.zeros((0, 2), np.int64)
        turned = np.arccos(np.clip(np.abs(np.einsum("ij,ij->i", self.normal[self.pairs[:, 0]], self.normal[self.pairs[:, 1]])), 0.0, 1.0))
        #: what a flat element misses of the curve it stands on, read off the turn to the ones beside it
        self.sag = np.zeros(len(self.ids))
        bend = turned < CORNER
        miss = turned * np.linalg.norm(self.centre[self.pairs[:, 0]] - self.centre[self.pairs[:, 1]], axis=1) / 4.0
        for side in (0, 1):
            np.maximum.at(self.sag, self.pairs[bend, side], miss[bend])
        #: the foot of a wall that is joined: the elements at a line where walls meet (more than two there, or two at a corner), and
        #: those nearer to it than half the thickest wall there
        corner = many > 2
        two = np.flatnonzero(many == 2)
        corner[two[~bend]] = True
        self.joint = np.zeros(len(self.ids), bool)
        self.joint[self.at_edge[corner[self.edge_of]]] = True
        if corner.any():
            from scipy.spatial import cKDTree
            thick = np.zeros(len(edge))
            np.maximum.at(thick, self.edge_of, self.wall[self.at_edge])
            at = 0.5 * (X[edge[corner, 0]] + X[edge[corner, 1]])
            d, k = cKDTree(at).query(self.centre)
            self.joint |= d <= np.hypot(0.5 * thick[corner][k], 0.5 * self.length[corner][k])


def read(deck, solids: Mapping[str, Any], *, scale: float = 1e3) -> dict[str, Any]:
    """The finished mesh (`deck`: shell_writers.read_bdf's reading, its lengths times `scale` in mm) against the CAD's `solids`
    ({the part's name in the file's groups: its solid, in mm}): {"faults": the places where it is not the CAD's metal, the largest
    first, "places": how many there are, "volume", "astray": {part: why its volume is no measure}}."""
    from meshpipeline.cad.shell_pairs import EVEN_SHARE
    from meshpipeline.engineer.routes.sheet_fea import _props

    s = _Sheet(deck, scale)
    at = {e: k for k, e in enumerate(s.ids)}
    rows: list[dict[str, Any]] = []
    astray: dict[str, str] = {}
    held = cad = 0.0
    for part, solid in solids.items():
        mine = np.array(sorted(at[e] for e in deck.groups.get(part, ()) if e in at), np.int64)
        if not len(mine):
            continue
        its, own = _props(solid, solid=True)[0], float((s.area[mine] * s.wall[mine]).sum()) - _shared(s, mine)
        held, cad = held + own, cad + its
        defl = DRAWN * float(s.wall[mine].min())
        body = _Body(solid, defl)
        bare = _bare(s, mine, body, part)
        if bare is None:
            astray[part] = AIR
            held, cad = held - own, cad - its
            rows += _places(s, mine, body, part, defl)
            continue
        rows += [*_places(s, mine, body, part, defl), *bare]
        # a wall is read to EVEN_SHARE of its thickness: more metal than that is elements where the part has ended
        if own > its * (1.0 + EVEN_SHARE):
            rows.append({"what": HEAVY, "part": part, "pct": round(100.0 * (own - its) / its, 2), "area_mm2": round((own - its) / float(np.median(s.wall[mine])), 2)})
    rows.sort(key=lambda r: -r["area_mm2"])
    out: dict[str, Any] = {"faults": rows[:MOST], "places": len(rows), "astray": astray}
    if cad > 0:
        out["volume"] = {"mesh_mm3": round(held, 3), "cad_mm3": round(cad, 3), "off_pct": round(100.0 * (held - cad) / cad, 2),
                         "meaning": "the elements' areas times their walls, what walls share where they meet counted once, against the "
                                    "CAD's own volume (+ more, - less); fillets and parts of it without elements are in the difference"}
    return out


def _places(s: _Sheet, mine: np.ndarray, body: _Body, part: str, defl: float) -> list[dict[str, Any]]:
    """The places of one part where its elements are not the CAD's metal."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n, wall = s.normal[mine], s.wall[mine]
    up, curved_up = body.way(s.middle[mine], n)
    down, curved_down = body.way(s.middle[mine], -n)
    there, off = up + down, 0.5 * (up - down)
    near = KNOWN * wall + 2.0 * s.sag[mine] + 2.0 * defl * (curved_up.astype(float) + curved_down.astype(float))
    kind = np.zeros(len(s.ids), np.int64)
    in_metal = np.isfinite(there)
    kind[mine] = np.select([~in_metal, in_metal & (there < wall - near), in_metal & (there > wall + near), in_metal & (np.abs(off) > near)],
                           [1, 2, 3, 4], 0)
    rounded = (curved_up & (up > 0.5 * wall + near)) | (curved_down & (down > 0.5 * wall + near))
    bad = np.flatnonzero(kind)
    if not len(bad):
        return []
    p = s.pairs[(kind[s.pairs[:, 0]] > 0) & (kind[s.pairs[:, 0]] == kind[s.pairs[:, 1]])]
    _n, group = connected_components(coo_matrix((np.ones(len(p)), (p[:, 0], p[:, 1])), shape=(len(s.ids),) * 2), directed=False)
    back = np.full(len(s.ids), -1, np.int64)
    back[mine] = np.arange(len(mine))
    out = []
    for g in np.unique(group[bad]):
        on = bad[group[bad] == g]
        k = int(kind[on[0]])
        foot = k == 3 and bool(s.joint[on].any())
        if foot:                        # (the way goes on through the wall that is joined there)
            on = on[~s.joint[on]]
            if not len(on):
                continue
        inside = np.zeros(len(s.ids), bool)
        inside[on] = True
        rim = np.bincount(s.edge_of, weights=inside[s.at_edge].astype(float), minlength=len(s.length))
        area, wide = float(s.area[on].sum()), float(s.wall[on].max())
        width = 2.0 * area / max(float(s.length[rim == 1].sum()), 1e-300)
        r = back[on]
        loose = k == 3 and _another(s, mine, on)
        if (float(np.ptp(s.centre[on], axis=0).max()) if loose else width) <= wide:
            continue                    # (no wider than its own wall; a wall's foot is a strip, so its length counts)
        if foot and not loose and np.average(rounded[r], weights=s.area[on]) > 0.5:
            continue                    # (the fillet at a wall's foot)
        mid = on[int(np.argmin(np.linalg.norm(s.centre[on] - np.average(s.centre[on], axis=0, weights=s.area[on]), axis=1)))]
        row: dict[str, Any] = {"what": LOOSE if loose else _WHAT[k], "part": part, "at_mm": [round(float(v), 3) for v in s.centre[mid]], "area_mm2": round(area, 2),
               "elements": len(on), "element_mm": round(math.sqrt(area / len(on)), 4), "mesh_wall_mm": round(float(np.median(s.wall[on])), 4)}
        if k == 1:
            row["mm"] = row["mesh_wall_mm"]
        else:
            row |= {"cad_wall_mm": round(float(np.median(there[r])), 4), "off_middle_mm": round(float(abs(np.median(off[r]))), 4)}
            row["mm"] = round(abs(row["cad_wall_mm"] - row["mesh_wall_mm"]), 4) if k in (2, 3) else row["off_middle_mm"]
        out.append(row)
    return out


def _bare(s: _Sheet, mine: np.ndarray, body: _Body, part: str) -> list[dict[str, Any]] | None:
    """Where the CAD's own faces lie further from the elements than the wall those carry reaches: half of it is the wall's own face, and
    as much again is room for a fillet or a corner. None when faces of the body stand there with no metal behind them."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    size = float(np.median(np.sqrt(s.area[mine])))
    tri = body.surface.xyz[body.surface.tris]
    at, area, of_face = _spread(tri, size)
    own = [(k, c) for k in mine.tolist() for c in ((0, 1, 2), (0, 2, 3))[:1 if s.four[k, 3] == s.four[k, 2] else 2]]
    of, flat = np.array([k for k, _c in own]), np.array([s.X[s.four[k, list(c)]] + s.middle[k] - s.centre[k] for k, c in own])
    _d, near = cKDTree(flat.mean(axis=1)).query(at, k=min(24, len(flat)))
    near = near.reshape(len(at), -1)
    gap = np.stack([_to_triangles(at, flat[near[:, j]]) - s.wall[of[near[:, j]]] for j in range(near.shape[1])], axis=1)
    best = gap.argmin(axis=1)
    over, wall = gap[np.arange(len(at)), best], s.wall[of[near[np.arange(len(at)), best]]]
    bad = np.flatnonzero(over > 0.0)
    if not len(bad):
        return []
    # points in cells of an element's size, and cells that touch, are one place
    cells, cell = np.unique(np.floor(at[bad] / size).astype(np.int64), axis=0, return_inverse=True)
    pairs = cKDTree(cells).query_pairs(1.8, output_type="ndarray")
    _n, group = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(cells),) * 2), directed=False)
    group = group[cell.reshape(-1)]
    out = []
    for g in range(_n):
        on = bad[group == g]
        far = on[int(np.argmax(over[on]))]
        reach = np.ptp(at[on], axis=0)
        if np.sort(reach)[1] <= float(wall[on].max()) or over[far] <= 0.5 * wall[far]:
            continue                    # (no wider than a wall; or it stands out by less than one: a fillet)
        a, b, c = tri[of_face[far]]
        out_of_it = np.cross(b - a, c - a)
        if not body.metal(at[far] - KNOWN * wall[far] * out_of_it / max(float(np.linalg.norm(out_of_it)), 1e-300)):
            return None
        out.append({"what": BARE, "part": part, "at_mm": [round(float(v), 3) for v in at[far]], "area_mm2": round(float(area[on].sum()), 2),
                    "size_mm": [round(float(v), 2) for v in reach], "mm": round(float(over[far] + 0.5 * wall[far]), 3),
                    "element_mm": round(float(np.sqrt(np.median(s.area[mine]))), 4), "mesh_wall_mm": round(float(wall[far]), 4)})
    return out


def _spread(tri: np.ndarray, size: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points spread evenly over the triangles, at least one each and one for every `size` squared; the area each stands for; its
    triangle)."""
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    many = np.maximum(np.ceil(area / size ** 2), 1).astype(np.int64)
    of = np.repeat(np.arange(len(tri)), many)
    k = np.arange(len(of)) - np.repeat(np.cumsum(many) - many, many)
    # (the first point is the middle; the ones after it step by the plane's golden ratio, folded back into the triangle)
    u, v = (1 / 3 + 0.7548776662466927 * k) % 1.0, (1 / 3 + 0.5698402909980532 * k) % 1.0
    over = u + v > 1.0
    u, v = np.where(over, 1.0 - u, u), np.where(over, 1.0 - v, v)
    t = tri[of]
    return t[:, 0] + u[:, None] * (t[:, 1] - t[:, 0]) + v[:, None] * (t[:, 2] - t[:, 0]), (area / many)[of], of


def _to_triangles(p: np.ndarray, t: np.ndarray) -> np.ndarray:
    """The distance from each point to its triangle."""
    a, b, c = t[:, 0], t[:, 1], t[:, 2]
    n = np.cross(b - a, c - a)
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    high = np.einsum("ij,ij->i", p - a, n)
    foot = p - high[:, None] * n
    inside = np.ones(len(p), bool)
    rim = np.full(len(p), np.inf)
    for u, v in ((a, b), (b, c), (c, a)):
        inside &= np.einsum("ij,ij->i", np.cross(v - u, foot - u), n) >= 0.0
        w = np.clip(np.einsum("ij,ij->i", p - u, v - u) / np.maximum(np.einsum("ij,ij->i", v - u, v - u), 1e-300), 0.0, 1.0)
        rim = np.minimum(rim, np.linalg.norm(p - u - w[:, None] * (v - u), axis=1))
    return np.where(inside, np.abs(high), rim)


def _shared(s: _Sheet, mine: np.ndarray) -> float:
    """The metal a part's elements count twice (mm3): a wall that stands on another one reaches to that one's middle, so half the
    other's thickness of it is in both. The one that goes through is the pair that lies flattest at the line."""
    own = np.zeros(len(s.ids), bool)
    own[mine] = True
    out = 0.0
    order = np.argsort(s.edge_of, kind="stable")
    start = np.searchsorted(s.edge_of[order], np.arange(len(s.many) + 1))
    for e in np.flatnonzero(s.many > 2):
        at = [int(k) for k in s.at_edge[order[start[e]:start[e + 1]]] if own[k]]
        if len(at) < 3:
            continue
        a = s.edge_mid[e]
        away = [_unit(np.cross(s.along[e], s.normal[k]) * np.sign(np.dot(np.cross(s.along[e], s.normal[k]), s.centre[k] - a) or 1.0)) for k in at]
        i, j = min(((i, j) for i in range(len(at)) for j in range(i)), key=lambda ij: float(away[ij[0]] @ away[ij[1]]))
        through = 0.5 * (s.wall[at[i]] + s.wall[at[j]])
        for n, k in enumerate(at):
            if n not in (i, j):
                lean = float(np.linalg.norm(np.cross(away[n], away[i])))
                out += 0.5 * through / max(lean, math.sin(CORNER)) * s.wall[k] * s.length[e]
    return out


def _unit(v: np.ndarray) -> np.ndarray:
    return v / max(float(np.linalg.norm(v)), 1e-300)


def _another(s: _Sheet, mine: np.ndarray, on: np.ndarray) -> bool:
    """Whether a wall that turns away from the place stands in it and is not joined: its nearest element there, no further than the
    two walls' halves and what the two elements reach themselves, lies at no line where walls meet."""
    from scipy.spatial import cKDTree

    d, k = cKDTree(s.centre[on]).query(s.centre[mine])
    turned = np.abs(np.einsum("ij,ij->i", s.normal[mine], s.normal[on][k])) < math.cos(CORNER)
    reach = 0.5 * (s.wall[on] + np.sqrt(s.area[on]))[k] + np.hypot(0.5 * s.wall[mine], np.sqrt(s.area[mine]))
    there = np.flatnonzero(turned & (d <= reach))
    return bool(len(there)) and not s.joint[mine[there[np.argmin(d[there])]]]


def words(f: Mapping[str, Any]) -> str:
    """One fault as the user reads it: what is wrong, how much, and where in millimetres."""
    def mm(v) -> str:
        return f"{float(v):,.0f}" if float(v) >= 1000 else f"{float(v):.4g}"

    if "at_mm" not in f:
        return f"The mesh carries {f['pct']:g}% more metal than the CAD: it reaches past the end of a wall"
    at = f"At ({', '.join(format(round(float(v), 1), 'g') for v in f['at_mm'])}) mm "
    what = f["what"]
    if what in (THINNER, THICKER):
        return f"{at}the mesh has a wall of {mm(f['mesh_wall_mm'])} mm where the CAD has {mm(f['cad_wall_mm'])} mm, over {mm(f['area_mm2'])} mm2"
    if what == ASIDE:
        return f"{at}the mesh's wall lies {mm(f['off_middle_mm'])} mm beside the CAD's, over {mm(f['area_mm2'])} mm2"
    if what == LOOSE:
        return f"{at}two walls that are one piece in the CAD share no node, so no load passes between them there"
    if what == BARE:
        return f"{at}a piece of the CAD, {' x '.join(mm(v) for v in f['size_mm'])} mm, has no elements"
    return f"{at}the mesh has {mm(f['area_mm2'])} mm2 of wall where the CAD has no metal"


def lighter(facts: Mapping[str, Any]) -> str:
    """What a thin mesh weighs less than its CAD where no place is missing: its rounded corners. "" within a wall's own reading."""
    from meshpipeline.cad.shell_pairs import EVEN_SHARE

    off = float((facts.get("volume") or {}).get("off_pct") or 0.0)
    if off >= -100.0 * EVEN_SHARE or any(f["what"] == BARE for f in facts.get("shape_faults") or []):
        return ""
    return (f"The thin mesh carries {-off:.1f}% less metal than the CAD: rounded corners where walls meet, and pieces no wider than a "
            "wall is thick, have no elements of their own.")


def of_build(work: Path, shape: Any, record: Mapping[str, Any], names: Mapping[str, str], set_: frozenset[str]) -> dict[str, Any]:
    """`read` on a finished build's own files, as its facts: the solver file in `work`, the CAD it was made from (sheet_fea.cad_shape),
    `record` of the mesher, `names` ({the part's name in the files: what it is called to the engineer}). A part whose wall the user `set_` stands as
    it was set, and one with solid elements of its own is not only its sheet: both are left out here, and named."""
    from meshpipeline.cad import fea_assembly as FA
    from meshpipeline.engines import shell_writers as SW

    solids = {f"Part_{k}": s for k, s in enumerate(FA.solids(shape), start=1)}
    thick = {str(f.get("part") or "") for f in record.get("faces") or [] if f.get("solid")}
    out: dict[str, Any] = {"not_held_to_the_cad": {names.get(p, p): why for p in solids for why in
                                                   (["its thickness is the one the user set"] if p in set_ else
                                                    ["it has solid elements too"] if p in thick else [])}}
    got = read(SW.read_bdf(work / "shell.bdf"), {p: s for p, s in solids.items() if p not in set_ and p not in thick})
    out["not_held_to_the_cad"] |= {names.get(p, p): why for p, why in got["astray"].items()}
    out["shape_faults"] = [{**r, "part": names.get(r["part"], r["part"]), "words": words(r)} for r in got["faults"]]
    if got["places"] > len(got["faults"]):
        out["shape_faults_in_all"] = got["places"]
    return {**out, **({"volume": got["volume"]} if got.get("volume") else {})}


__all__ = ["ASIDE", "BARE", "EMPTY", "HEAVY", "LOOSE", "THICKER", "THINNER", "of_build", "read"]
