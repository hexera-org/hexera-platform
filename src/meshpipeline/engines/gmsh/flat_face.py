# Responsibility: Mesh a large round face (a cylinder, a cone) unrolled flat, with gmsh's own mesher and the sizes in
#                 force, and roll the mesh back onto it. gmsh tests every new node of a face on a closed surface against
#                 300 points of every curve round it, one after the other (meshGFace.cpp trueBoundary, 4.15.2): a tube
#                 with 64 curves and 316,000 triangles took 60 s on one core where the same face with none takes 11 s,
#                 and flat faces are never tested. Both shapes unroll with no distortion at all, so the mesher does on
#                 the plane what it does on the face.
# Boundaries: which faces and their mesh, never sizes: they are the background field's, read at the place on the part.
#             A face it cannot unroll, or that a control meshes its own way (own_way), is gmsh's as before.
# Collaborates with: engineer/gmsh_prep.surfaces (every surface mesh of the FEA route comes through it),
#                    engines/gmsh/gmsh_log.py (the log names the face, never its copy).
from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np

from meshpipeline.engines.gmsh.gmsh_log import named

logger = logging.getLogger(__name__)

#: what the test costs, seconds for each triangle and curve of the face (0.85 to 2.4 mm triangles, 8 to 60 holes,
#: 22 Dec: 1.4 to 1.7e-6): only a face it costs more than unrolling does is unrolled, every other is gmsh's as before
TEST_COSTS_S = 1.5e-6
WORTH_S = 1.0
#: the unrolled place and the CAD's agree to this share of the face's size, or the face is gmsh's
AGREES = 1e-7
#: two curves meet where their ends are this close, of the outline's shortest step: far less than it, far more than CAD
#: leaves between them
MEETS = 0.1
#: segments of an outline looked at together
BLOCK = 512
#: on the model: faces a control meshes its own way (another mesher, several as one, in rows)
OWN_WAY = "meshpipeline.own_way"
#: the last faces unrolled, as "F12=80"
COPIES = "meshpipeline.unrolled"
#: ...and the faces whose unrolled copy came out with no triangles, so gmsh made them on the face itself, at the same sizes
ITSELF = "meshpipeline.not_unrolled"
#: size fields that are a number at a place, wherever it is asked from, and the two that also ask on which face
_AT_A_PLACE = {"Distance", "Threshold", "Min", "Max", "MathEval", "Box", "Ball", "Cylinder", "Frustum", "Structured",
               "PostView", "Param"}
_ON_A_FACE = {"Constant", "Restrict"}
FRONTAL = 6
#: the faces that unroll with no distortion
ROUND = ("Cylinder", "Cone")


def own_way(gmsh, faces: Iterable[int]) -> None:
    """These faces are meshed the way a control set on them, never unrolled."""
    had = list(gmsh.model.getAttribute(OWN_WAY)) if OWN_WAY in gmsh.model.getAttributeNames() else []
    gmsh.model.setAttribute(OWN_WAY, sorted({*had, *(str(int(f)) for f in faces)}))


@dataclass
class _Roll:
    """A round face unrolled: the plane's x, y from the face's own (angle, along) and back, and the part's x, y, z from
    the plane's as gmsh reads an expression."""
    centre: np.ndarray              # on the axis, where `along` is 0
    axis: np.ndarray                # the axis for one unit of `along`
    a: np.ndarray                   # across it at angle 0, unit
    b: np.ndarray                   # ...and at 90 degrees
    r0: float                       # the radius at `along` 0
    k: float                        # ...and what each unit adds (0: a cylinder)
    mid: float                      # the middle of the angles
    start: float = 0.0              # a cone: how far along the slant the plane's 0 is

    @property
    def slant(self) -> float:
        return math.hypot(float(np.linalg.norm(self.axis)), self.k)

    @property
    def turn(self) -> float:
        """How much the plane turns for a turn of a cone."""
        return abs(self.k) / self.slant

    def flat(self, uv: np.ndarray) -> np.ndarray:
        u, v = uv[:, 0] - self.mid, uv[:, 1]
        if not self.k:
            return np.column_stack([self.r0 * u, v * self.slant])
        rho = (self.r0 + self.k * v) / self.turn
        side = math.copysign(1.0, self.k)
        return np.column_stack([rho * np.cos(u * self.turn) - self.start, side * rho * np.sin(u * self.turn)])

    def back(self, xy: np.ndarray) -> np.ndarray:
        x, y = xy[:, 0], xy[:, 1]
        if not self.k:
            return np.column_stack([x / self.r0 + self.mid, y / self.slant])
        x, side = x + self.start, math.copysign(1.0, self.k)
        return np.column_stack([np.arctan2(side * y, x) / self.turn + self.mid,
                                (np.hypot(x, y) * self.turn - self.r0) / self.k])

    def at(self, uv: np.ndarray) -> np.ndarray:
        u, v = uv[:, :1], uv[:, 1:]
        return self.centre + v * self.axis + (self.r0 + self.k * v) * (np.cos(u) * self.a + np.sin(u) * self.b)

    def expressions(self) -> list[str]:
        def n(v: float) -> str:          # (gmsh reads no exponent, and no sign after another)
            return f"({v:.20f})"
        if not self.k:
            u, v, r = f"(x/{n(self.r0)}+{n(self.mid)})", f"(y/{n(self.slant)})", n(self.r0)
        else:
            x = f"(x+{n(self.start)})"
            far = f"sqrt({x}*{x}+y*y)"
            # (no angle here reaches half a turn, so half of it has one tangent)
            u = f"({n(math.copysign(2.0, self.k) / self.turn)}*atan(y/({far}+{x}))+{n(self.mid)})"
            r = f"({far}*{n(self.turn)})"
            v = f"(({r}-{n(self.r0)})/{n(self.k)})"
        return [f"{n(c)}+{n(d)}*{v}+{r}*({n(p)}*cos({u})+{n(q)}*sin({u}))" for c, d, p, q in
                zip(*(w.tolist() for w in (self.centre, self.axis, self.a, self.b)), strict=True)]


@dataclass
class _Flat:
    """One face with its unrolled copy in the model."""
    face: int
    roll: _Roll
    #: the copy's boundary: plane places, and the node each stands for
    xy: np.ndarray
    node: np.ndarray
    loops: list[np.ndarray]
    #: the mesh of each of its curves the copy was made on
    curves: dict[int, np.ndarray]
    copy: int = 0
    own: list[tuple[int, int]] = field(default_factory=list)
    real: dict[int, int] = field(default_factory=dict)


def rolled(gmsh, f: int, uv: np.ndarray) -> _Roll | None:
    """The face as a roll, from its own places; None when it is no cylinder or cone after all."""
    def at(p: list[tuple[float, float]]) -> np.ndarray:
        return np.asarray(gmsh.model.getValue(2, f, np.asarray(p, float).ravel())).reshape(-1, 3)
    lo, hi = uv.min(axis=0), uv.max(axis=0)
    v = [float(lo[1]), float(hi[1])]
    if not v[1] > v[0]:
        return None
    p = at([(w, h) for h in v for w in (0.0, math.pi, math.pi / 2)]).reshape(2, 3, 3)
    c = (p[:, 0] + p[:, 1]) / 2
    r = [float(np.linalg.norm(p[i, 0] - c[i])) for i in (0, 1)]
    if min(r) <= 0:
        return None
    big = int(np.argmax(r))
    a, b = (p[big, 0] - c[big]) / r[big], (p[big, 2] - c[big]) / r[big]
    axis = (c[1] - c[0]) / (v[1] - v[0])
    k = (r[1] - r[0]) / (v[1] - v[0])
    if abs(k) * (v[1] - v[0]) <= AGREES * max(r):
        k = 0.0
    roll = _Roll(c[0] - axis * v[0], axis, a, b, r[0] - k * v[0], k, float(lo[0] + hi[0]) / 2)
    if k:
        roll.start = (roll.r0 + k * sum(v) / 2) / roll.turn
    size = float(np.linalg.norm(np.ptp(at(uv.tolist()), axis=0))) or 1.0
    if np.abs(roll.at(uv) - at(uv.tolist())).max() > AGREES * size:
        return None
    return roll


def _outline(gmsh, f: int, curves: list[int]) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """The mesh of the face's curves on the face: (places (angle, along), their nodes, segments as pairs of places). A
    seam's nodes are there once on each side."""
    mesh, places, nodes, segs, at = gmsh.model.mesh, [], [], [], 0
    for c in sorted(set(curves)):
        ends = np.asarray(mesh.getElementsByType(1, c)[1], np.int64).reshape(-1, 2)
        inner, _xyz, t = mesh.getNodes(1, c, includeBoundary=False, returnParametricCoord=True)
        order = np.argsort(t)
        inner, t = np.asarray(inner, np.int64)[order], np.asarray(t, float)[order]
        lo, hi = (float(b[0]) for b in gmsh.model.getParametrizationBounds(1, c))
        # (its end points, each with its place along the curve: a closed curve has one, at both ends)
        tips = np.setdiff1d(ends, inner)
        xyz = np.array([mesh.getNode(int(n))[0] for n in tips]).reshape(-1, 3)
        if not len(tips) or len(ends) != len(inner) + 1:
            return None
        first, last = (int(tips[np.linalg.norm(xyz - np.asarray(gmsh.model.getValue(1, c, [w])), axis=1).argmin()])
                       for w in (lo, hi))
        chain = np.concatenate([[first], inner, [last]])
        if {tuple(sorted(e)) for e in ends.tolist()} != {tuple(sorted(e)) for e in zip(chain[:-1].tolist(), chain[1:].tolist(), strict=True)}:
            return None
        for side in range(curves.count(c)):
            places.append(np.asarray(gmsh.model.reparametrizeOnSurface(1, c, np.concatenate([[lo], t, [hi]]), f, side)).reshape(-1, 2))
            nodes.append(chain)
            k = at + np.arange(len(ends))
            segs.append(np.column_stack([k, k + 1]))
            at += len(chain)
    return np.concatenate(places), np.concatenate(nodes), np.concatenate(segs)


def steps(gmsh, c: int) -> np.ndarray:
    return np.asarray(gmsh.model.mesh.getElementsByType(1, c)[1], np.int64)


def _loops(xy: np.ndarray, node: np.ndarray, segs: np.ndarray) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]] | None:
    """The outline as closed loops on the plane, the outer one first; None when it is not simple loops."""
    step = float(np.linalg.norm(xy[segs[:, 0]] - xy[segs[:, 1]], axis=1).min())
    if step <= 0:
        return None
    # one place for each node, two for one on a seam: those that are not at its first place are at its second. (The
    # curves of real CAD miss each other where they meet: by 0.0014 mm on a tube whose steps are 0.56 mm)
    who = np.full(len(xy), -1)
    first: list[int] = []
    for _side in (0, 1):
        left = np.flatnonzero(who < 0)
        _n, at, of = np.unique(node[left], return_index=True, return_inverse=True)
        here = np.linalg.norm(xy[left] - xy[left[at]][of], axis=1) <= MEETS * step
        who[left[here]] = len(first) + of[here]
        first += left[at].tolist()
    if (who < 0).any():
        return None
    e = who[segs]
    n = len(first)
    if (np.bincount(e.ravel(), minlength=n) != 2).any():
        return None
    beside = np.argsort(e.ravel(), kind="stable").reshape(n, 2)
    seen, loops = np.zeros(len(e), bool), []
    for s in range(len(e)):
        if seen[s]:
            continue
        loop, here, at = [], s, int(e[s, 0])
        while not seen[here]:
            seen[here] = True
            loop.append(at)
            at = int(e[here].sum() - at)
            here = int(beside[at][beside[at] // 2 != here][0] // 2)
        loops.append(np.array(loop))
    p = xy[first]

    def area(q: np.ndarray) -> float:
        x, y = p[q].T
        return 0.5 * float(np.sum(x * np.roll(y, -1) - y * np.roll(x, -1)))
    size = [area(q) for q in loops]
    loops = [q if a > 0 else q[::-1] for q, a in zip(loops, size, strict=True)]
    return p, node[first], [loops[i] for i in np.argsort([-abs(a) for a in size])]


def crossing(p: np.ndarray, n: np.ndarray) -> np.ndarray:
    """(k, 2) the segments that cross, of (n, 2, 2) places on a plane and (n, 2) nodes: those that share a node left out."""
    lo, hi, out = p.min(axis=1), p.max(axis=1), []

    def side(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
        return (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    for s in range(0, len(p), BLOCK):
        i, j = np.nonzero((lo[s:s + BLOCK, None] <= hi[None]).all(axis=2) & (hi[s:s + BLOCK, None] >= lo[None]).all(axis=2))
        i = i + s
        k = (i < j) & ~(n[i][:, :, None] == n[j][:, None, :]).any(axis=(1, 2))
        i, j = i[k], j[k]
        a, b, c, d = p[i, 0], p[i, 1], p[j, 0], p[j, 1]
        on = (side(a, b, c) * side(a, b, d) < 0) & (side(c, d, a) * side(c, d, b) < 0)
        out.append(np.column_stack([i[on], j[on]]))
    return np.concatenate(out) if out else np.zeros((0, 2), np.int64)


def _worth(gmsh, f: int, curves: list[int], xy: np.ndarray, segs: np.ndarray) -> bool:
    """Whether gmsh's test costs more on this face than unrolling it: its triangles, from the steps along its edges."""
    h = np.linalg.norm(xy[segs[:, 0]] - xy[segs[:, 1]], axis=1)
    n = float(gmsh.model.occ.getMass(2, f)) / (math.sqrt(3) / 4 * float(np.average(h, weights=h)) ** 2)
    return n * len(curves) * TEST_COSTS_S > WORTH_S


def _plan(gmsh, base: int | None) -> list[_Flat]:
    number = gmsh.option.getNumber
    if base is None or number("Mesh.Algorithm") != FRONTAL or number("Mesh.RecombineAll") or \
            any(number(f"Mesh.{k}") for k in ("MeshSizeFromPoints", "MeshSizeFromCurvature", "MeshSizeExtendFromBoundary")):
        return []
    fields = gmsh.model.mesh.field
    if {fields.getType(x) for x in fields.list()} - _AT_A_PLACE - _ON_A_FACE:
        return []
    left = {int(x) for x in gmsh.model.getAttribute(OWN_WAY)} if OWN_WAY in gmsh.model.getAttributeNames() else set()
    seen, full = number("Mesh.MeshOnlyVisible"), number("Mesh.MeshOnlyEmpty")
    out = []
    for _d, f in gmsh.model.getEntities(2):
        if f in left or gmsh.model.getType(2, f) not in ROUND or gmsh.model.mesh.getEmbedded(2, f):
            continue
        if (seen and not gmsh.model.getVisibility(2, f)) or (full and len(gmsh.model.mesh.getElements(2, f)[0])):
            continue
        # (a face that takes another's mesh is a copy, not made)
        if gmsh.model.mesh.getPeriodic(2, [f])[0] != f:
            continue
        curves = [abs(int(c)) for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=True)]
        try:
            got = _outline(gmsh, f, curves)
            roll = rolled(gmsh, f, got[0]) if got is not None else None
            if got is None or roll is None:
                continue
            xy = roll.flat(got[0])
            part = roll.at(got[0])
            flat, through = (np.linalg.norm(x[got[2][:, 0]] - x[got[2][:, 1]], axis=1) for x in (xy, part))
            # (a step is as long on the plane as round the face, at most half a circle: a longer one jumped the seam)
            if (flat > through * (math.pi / 2 + 1e-6)).any():
                continue
            if not _worth(gmsh, f, curves, xy, got[2]):
                continue
            # (22 Dec: two arcs 0.6 mm apart, their segments crossing: gmsh split them on the copy round after round)
            if len(crossing(xy[got[2]], got[1][got[2]])):
                continue
            rings = _loops(xy, got[1], got[2])
        except Exception as exc:  # noqa: BLE001 - this face is gmsh's, as before
            logger.info("face %d is not unrolled: %s", f, str(exc)[:160])
            continue
        if rings is not None:
            out.append(_Flat(f, roll, *rings, curves={c: steps(gmsh, c) for c in set(curves)}))
    return out


def _put(gmsh, flat: _Flat) -> None:
    """The unrolled face in the model: each loop two curves through the very nodes of the face's own."""
    geo, mesh = gmsh.model.geo, gmsh.model.mesh
    # (gmsh's own geometry counts from 1, whatever the CAD's has taken; and it may hold what the model no longer shows: a new
    # point on the number of an old one leaves its curve where the old one was, and gmsh says that the border crosses itself)
    for d in (0, 1, 2):
        geo.setMaxTag(d, max([geo.getMaxTag(d), *(t for _d, t in gmsh.model.getEntities(d))]))
    points = np.array([geo.addPoint(float(x), float(y), 0.0) for x, y in flat.xy])
    flat.own += [(0, int(p)) for p in points]
    rings, halves = [], []
    for loop in flat.loops:
        cut = len(loop) // 2
        for q in (loop[:cut + 1], np.append(loop[cut:], loop[0])):
            halves.append((geo.addPolyline(points[q].tolist()), q))
        rings.append(geo.addCurveLoop([halves[-2][0], halves[-1][0]]))
    flat.copy = geo.addPlaneSurface(rings)
    flat.own += [(1, c) for c, _q in halves] + [(2, flat.copy)]
    geo.synchronize()
    n = int(mesh.getMaxNodeTag()) + 1
    tags = np.arange(n, n + len(points))
    flat.real = dict(zip(tags.tolist(), flat.node.tolist(), strict=True))
    xyz = np.column_stack([flat.xy, np.zeros(len(points))])
    for _c, q in halves:
        mesh.addNodes(0, int(points[q[0]]), [int(tags[q[0]])], xyz[q[0]])
        mesh.addElementsByType(int(points[q[0]]), 15, [], [int(tags[q[0]])])
    for c, q in halves:
        if len(q) > 2:
            mesh.addNodes(1, c, tags[q[1:-1]], xyz[q[1:-1]].ravel(), np.linspace(0.0, 1.0, len(q))[1:-1])
        mesh.addElementsByType(c, 1, [], np.column_stack([tags[q[:-1]], tags[q[1:]]]).ravel())


@contextmanager
def _sizes(gmsh, base: int, flats: list[_Flat]) -> Iterator[None]:
    """The sizes in force read, for a place on an unrolled face, at that place on the part: every field's own answer
    there, on the face it is."""
    f = gmsh.model.mesh.field
    had: list[tuple[int, list[int]]] = []
    added: list[int] = []

    def add(kind: str) -> int:
        added.append(f.add(kind))
        return added[-1]
    try:
        for x in f.list():
            if f.getType(x) not in _ON_A_FACE:
                continue
            on = [int(t) for t in f.getNumbers(x, "SurfacesList")]
            inside = set(on)
            if f.getNumber(x, "IncludeBoundary"):
                vols = [(3, int(t)) for t in f.getNumbers(x, "VolumesList")]
                inside |= {abs(int(t)) for d, t in gmsh.model.getBoundary(vols, combined=False)} if vols else set()
            more = [w.copy for w in flats if w.face in inside]
            if more:
                had.append((x, on))
                f.setNumbers(x, "SurfacesList", on + more)
        rest = add("Restrict")
        f.setNumber(rest, "InField", base)
        mine = {e for w in flats for e in w.own}
        for d, name in ((2, "SurfacesList"), (3, "VolumesList")):
            f.setNumbers(rest, name, [t for _d, t in gmsh.model.getEntities(d) if (d, t) not in mine])
        every = [rest]
        for w in flats:
            there = add("Param")
            f.setNumber(there, "InField", base)
            for name, text in zip(("FX", "FY", "FZ"), w.roll.expressions(), strict=True):
                f.setString(there, name, text)
            only = add("Restrict")
            f.setNumber(only, "InField", there)
            f.setNumbers(only, "SurfacesList", [w.copy])
            every.append(only)
        top = add("Min")
        f.setNumbers(top, "FieldsList", every)
        f.setAsBackgroundMesh(top)
        yield
    finally:
        f.setAsBackgroundMesh(base)
        for x, on in had:
            f.setNumbers(x, "SurfacesList", on)
        for x in reversed(added):
            f.remove(x)


def _roll_back(gmsh, flat: _Flat) -> None:
    """The copy's mesh taken off it and put on the face."""
    mesh = gmsh.model.mesh
    tris = np.asarray(mesh.getElementsByType(2, flat.copy)[1], np.int64).reshape(-1, 3)
    if not len(tris):
        raise RuntimeError(f"surface {flat.face} was not meshed")
    # (gmsh splits the curves round a face it cannot mesh, and one of them may be this face's too)
    if any(not np.array_equal(steps(gmsh, c), was) for c, was in flat.curves.items()):
        raise RuntimeError(f"a curve of surface {flat.face} was meshed again meanwhile")
    tags, xyz, _ = mesh.getNodes(2, flat.copy)
    tags = np.asarray(tags, np.int64)
    xy = np.asarray(xyz).reshape(-1, 3)[:, :2]
    uv = flat.roll.back(xy)
    to = np.zeros(int(max(tris.max(), tags.max(initial=0))) + 1, np.int64)
    n = int(mesh.getMaxNodeTag()) + 1
    to[tags] = np.arange(n, n + len(tags))
    for was, real in flat.real.items():
        if was < len(to):
            to[was] = real
    if len(tags):
        mesh.addNodes(2, flat.face, to[tags], gmsh.model.getValue(2, flat.face, uv.ravel()), uv.ravel())
    # (gmsh's own rule: the triangles go round the face's outward normal)
    where = np.zeros((len(to), 2))
    where[tags] = xy
    where[list(flat.real)] = flat.xy
    big = where[tris]
    e1, e2 = big[:, 1] - big[:, 0], big[:, 2] - big[:, 0]
    turn = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    k = int(np.abs(turn).argmax())
    p, q, r = flat.roll.at(flat.roll.back(big[k]))
    out = np.asarray(gmsh.model.getNormal(flat.face, flat.roll.back(big[k].mean(axis=0, keepdims=True)).ravel()))
    tris = np.where((turn > 0)[:, None], tris, tris[:, ::-1])
    if float(np.dot(np.cross(q - p, r - p), out)) * turn[k] < 0:
        tris = tris[:, ::-1]
    mesh.addElementsByType(flat.face, 2, [], to[tris].ravel())


def _away(gmsh, flats: list[_Flat]) -> None:
    own = [e for w in flats for e in w.own]
    if own:
        gmsh.model.mesh.clear([e for d in (2, 1, 0) for e in own if e[0] == d])
        for d in (2, 1, 0):
            gmsh.model.geo.remove([e for e in own if e[0] == d])
        gmsh.model.geo.synchronize()


@contextmanager
def _only(gmsh, faces: list[int], copies: list[_Flat]) -> Iterator[None]:
    """gmsh makes every face but these for the moment, and with them the copies."""
    names = ("Mesh.MeshOnlyVisible", "Mesh.Renumber")
    was = {name: gmsh.option.getNumber(name) for name in names}
    hidden = [] if was["Mesh.MeshOnlyVisible"] else \
        [e for e in gmsh.model.getEntities() if not gmsh.model.getVisibility(*e)]
    seen = [(2, f) for f in faces if gmsh.model.getVisibility(2, f)]
    try:
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
        gmsh.option.setNumber("Mesh.Renumber", 0)               # (the copies' edges are known by their nodes' numbers)
        gmsh.model.setVisibility(hidden, 1)
        # (a visible curve without gmsh's own "done" mark has it make every curve again: the copies' carry none)
        gmsh.model.setVisibility([(2, f) for f in faces] + [e for w in copies for e in w.own if e[0] < 2], 0)
        yield
    finally:
        gmsh.model.setVisibility(seen, 1)
        gmsh.model.setVisibility(hidden, 0)
        for name, value in was.items():
            gmsh.option.setNumber(name, value)


def _gmsh_makes(gmsh, faces: list[int]) -> None:
    """These faces, still empty, by gmsh itself; every other face stays. (One it cannot mesh has it split the curves
    round it and empty every face on them, to be made with it: those are given to it too, each once.)"""
    was = gmsh.option.getNumber("Mesh.MeshOnlyEmpty")
    given: set[int] = set()
    own_way(gmsh, faces)
    try:
        gmsh.option.setNumber("Mesh.MeshOnlyEmpty", 1)
        while new := set(faces) - given:
            given |= new
            with _only(gmsh, [t for _d, t in gmsh.model.getEntities(2) if t not in given], []):
                gmsh.model.mesh.generate(2)
            faces = empty(gmsh)
    finally:
        gmsh.option.setNumber("Mesh.MeshOnlyEmpty", was)


def generate(gmsh, base: int | None, curves: bool = True) -> list[int]:
    """gmsh's surface mesh (generate(2)) at the sizes of the field `base`, the one in force, with the large round faces
    unrolled for it; the curves too unless they stand already. The faces unrolled. One whose copy comes out empty is made by
    gmsh on the face itself and counted (ITSELF); a face gmsh itself stops at stops the build as ever."""
    mesh = gmsh.model.mesh
    flats: list[_Flat] = []
    try:
        if any(gmsh.model.getType(2, t) in ROUND for _d, t in gmsh.model.getEntities(2)):
            if curves:
                mesh.generate(1)
            flats = _plan(gmsh, base)
            for w in flats:
                _put(gmsh, w)
    except Exception as exc:  # noqa: BLE001 - every face is gmsh's, as before
        logger.warning("no face is unrolled: %s", str(exc)[:200])
        _away(gmsh, flats)
        flats = []
    if not flats:
        mesh.generate(2)
        return []
    # (read by engines/gmsh/gmsh_log: the log names the face, never its copy)
    copies = [f"F{w.face}={w.copy}" for w in flats]
    gmsh.model.setAttribute(COPIES, copies)
    print("unrolled: " + " ".join(copies), flush=True)
    stopped, left = None, []
    try:
        with _only(gmsh, [w.face for w in flats], flats), _sizes(gmsh, int(base or 0), flats):
            try:
                mesh.generate(2)
            except Exception as exc:  # noqa: BLE001 - raised below unless it is a copy's
                stopped = exc
        for w in flats:
            try:
                _roll_back(gmsh, w)
            except Exception as exc:  # noqa: BLE001 - gmsh makes this face itself
                logger.info("face %d did not mesh unrolled: %s", w.face, str(exc)[:160])
                mesh.clear([(2, w.face)])
                left.append(w.face)
    finally:
        _away(gmsh, flats)
    if stopped is not None and not {(what, n) for what, n in named(str(stopped))} & {("surface", w.copy) for w in flats}:
        raise stopped
    if left:
        gmsh.model.setAttribute(ITSELF, sorted({*made_itself(gmsh), *(f"F{f}" for f in left)}))
        _gmsh_makes(gmsh, left if stopped is None else empty(gmsh))
    if gmsh.option.getNumber("Mesh.Renumber"):
        mesh.renumberNodes()
        mesh.renumberElements()
    return [w.face for w in flats if w.face not in left]


def made_itself(gmsh) -> list[str]:
    """The faces that did not mesh unrolled (ITSELF), as "F12"."""
    return list(gmsh.model.getAttribute(ITSELF)) if ITSELF in gmsh.model.getAttributeNames() else []


def empty(gmsh) -> list[int]:
    return [t for _d, t in gmsh.model.getEntities(2) if not any(len(e) for e in gmsh.model.mesh.getElements(2, t)[1])]
