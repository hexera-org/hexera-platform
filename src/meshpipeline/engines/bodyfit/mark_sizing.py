# Responsibility: A SIZE IN MM ON A FACE, ALONG AN EDGE OR FACES MESHED AS ONE, ON THE HEX-CORE / BODY-FITTED ENGINE (docs/RULES.md VER-mark7): the place carried in the plan (Opus's face sizes, engineer/routes/hexcore._write_marks), the wall's own CAD faces that lie on it found on the first wall mesh (match), and the wall meshed again with the size there - a size under the cells there by a size that grows back to the wall's own cells at the wall's rate, coarser by a size that grows from the neighbours' cells to the size asked inside the face (sizer) - every other face as it was.
# Boundaries: pure numpy beside gmsh's own calls; it reads the picked places cfd_picked resolved (picked_<n>.stl, metres) and the plan; it chooses no engine and tells nothing itself - the driver's ask lines say what was planned and cfd_requirements' report measures what was built there (CFDREQ-35).
# Collaborates with: engineer/routes/hexcore._write_marks (the marks in the plan), engines/bodyfit/bodyfit_mesh.surface and internal_mesh.surface (match + sizer), engines/cfd_picked (resolve / framed / measure).
"""A SIZE ON A PICKED FACE, ON THE BODY-FITTED ENGINE (VER-mark7).

The engine meshes the wall on the CAD's own faces (gmsh). A face picked on the finished mesh is found among them by
where it lies: the first wall mesh's triangles on a gmsh face are tested against points spread over the picked
triangles; a face whose triangles mostly lie on them is the picked face. The wall is then meshed again with a size
callback on top of the engine's own sizes:

- a size under the face's cells: min(engine size, target + rate x distance to the picked place) - the target on
  the face, growing back to the engine's cells at the wall's own rate (no jump at the face's edge);
- a size over them: on the picked faces only, max(engine size, min(target, edge size + rate x distance to
  the face's rim)) - the neighbours' cells at the rim, growing to the target inside; MeshSizeMax raised to it.

Every size is Opus's own, in mm (the plan's marks carry "what": "size" with "mm", or AS_ONE).
"""
from __future__ import annotations

import logging
import math
from collections.abc import Mapping

import numpy as np

logger = logging.getLogger(__name__)

RULE = "VER-mark7"
#: the plan's key
PLAN_KEY = "marks"
#: a mark that asks its faces meshed as one surface (gmsh compound), not a size
AS_ONE = "as_one"
#: the most points one picked place is carried by in the plan
MAX_POINTS = 20_000
#: a gmsh face is the picked face when at least this share of its triangles' centres lie on the picked place
COVER_SHARE = 0.6
#: ...within this share of the wall cell of it (the CAD tessellation and the wall mesh differ by their chords)
NEAR_SHARE = 0.25


def _tree(pts: np.ndarray):
    try:
        from scipy.spatial import cKDTree
        return cKDTree(pts)
    except ImportError:  # pragma: no cover - scipy is in the image
        return None


def _nearest(tree, pts: np.ndarray, q: np.ndarray) -> np.ndarray:
    if tree is not None:
        return tree.query(q, k=1)[0]
    out = np.empty(len(q))
    for i in range(0, len(q), 2048):
        d = np.linalg.norm(q[i:i + 2048, None, :] - pts[None, :, :], axis=2)
        out[i:i + 2048] = d.min(axis=1)
    return out


def _edges(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    return np.concatenate([np.linalg.norm(X[T[:, a]] - X[T[:, b]], axis=1) for a, b in ((0, 1), (1, 2), (2, 0))])


def match(marks: list[dict], per: Mapping[int, np.ndarray], X: np.ndarray, h_mm: float, *,
          surfaces: set[int] | None = None) -> list[dict]:
    """The gmsh faces each picked place lies on, from the first wall mesh: `per` {surface: triangles (node tags)},
    `X` node coordinates by tag (mm). Returns per mark {id, surfaces, before_mm (median edge on them), target_mm,
    kind ("finer" | "coarser")} - kind from the target against the cells it had. `surfaces`: only these may match
    (the internal route's wall faces)."""
    out: list[dict] = []
    for m in marks or ():
        pts = np.asarray(m.get("pts_m") or [], float).reshape(-1, 3) * 1000.0
        rec = {"id": m.get("id"), "surfaces": [], "what": m.get("what")}
        if not len(pts):
            out.append(rec)
            continue
        tree = _tree(pts)
        tol = max(NEAR_SHARE * float(h_mm), 1e-9)
        hit = []
        for s, T in per.items():
            if surfaces is not None and s not in surfaces:
                continue
            if not len(T):
                continue
            c = X[T].mean(axis=1)
            if float((_nearest(tree, pts, c) <= tol).mean()) >= COVER_SHARE:
                hit.append(int(s))
        rec["surfaces"] = hit
        if hit and m.get("what") == AS_ONE:
            out.append(rec)       # faces meshed as one: the surfaces found are all it needs (compound)
            continue
        if hit and not m.get("mm"):
            out.append(rec)       # a place with no size: nothing to hold there
            continue
        if hit:
            T = np.vstack([per[s] for s in hit])
            before = float(np.median(_edges(X, T)))
            rec["before_mm"] = before
            target = float(m["mm"])
            rec["target_mm"] = target
            rec["kind"] = "finer" if target < before else "coarser"
            rec["pts_mm"] = pts
            if m.get("line_m"):
                # A SIZE ALONG AN EDGE: matched on the faces either side, held along the edge's own points only - a
                # band that grows back to the faces' cells at the wall's rate (a coarser ask along an edge leaves it)
                line = np.asarray(m["line_m"], float).reshape(-1, 3) * 1000.0
                rec["pts_mm"], rec["line_m"] = line, True
                line_T = np.vstack([per[s] for s in hit])
                near_line = _nearest(_tree(line), line, X[line_T].mean(axis=1)) <= max(2.0 * target, tol)
                if near_line.any():
                    rec["before_mm"] = float(np.median(_edges(X, line_T[near_line])))
                # the size asked along the edge is held there whatever the engine had: finer than the wall's cell it is
                # a band (grown back at the wall's rate); coarser than the edge's own cells, the engine's sharp-edge
                # sizing on that curve stands down (curves_on_lines) - the user's size wins
                rec["kind"] = "finer" if target < float(h_mm) else "kept"
                rec["replaces_edge"] = bool(target > rec["before_mm"])
                out.append(rec)
                continue
            rim = []
            for s in hit:
                tt = per[s]
                e = np.sort(np.vstack([tt[:, [0, 1]], tt[:, [1, 2]], tt[:, [2, 0]]]), axis=1)
                u, cnt = np.unique(e, axis=0, return_counts=True)
                rim.append(X[np.unique(u[cnt == 1])])
            rec["rim_mm"] = np.vstack(rim) if rim else np.zeros((0, 3))
            if before < target < float(h_mm):
                # coarser than the cells it had, finer than the wall's: the engine's own sharp-edge cells round it made
                # it finer. They stand down there (curves_on_lines) and the size asked is held as any finer one
                rec["kind"], rec["replaces_edge"] = "finer", True
        out.append(rec)
    return out


class _Near:
    """The distance from one point to the nearest of `pts`, asked a point at a time by the mesher (a million times on a
    wall of 130,000 triangles). The answer is exact: space is cut into boxes of side `box`, and a box asked in keeps the
    points that can be nearest to anything inside it."""

    def __init__(self, pts: np.ndarray, box: float):
        from scipy.spatial import cKDTree
        self.pts = np.asarray(pts, float).reshape(-1, 3)
        self.tree, self.box = cKDTree(self.pts), float(box)
        self.lo, self.hi = self.pts.min(axis=0).tolist(), self.pts.max(axis=0).tolist()
        self.kept: dict[tuple[int, int, int], list] = {}

    def __call__(self, x: float, y: float, z: float, far: float) -> float:
        """The distance, or `far` when nothing is nearer than that."""
        (a, b, c), (d, e, f) = self.lo, self.hi
        if math.hypot(max(a - x, x - d, 0.0), max(b - y, y - e, 0.0), max(c - z, z - f, 0.0)) >= far:
            return far
        at = (math.floor(x / self.box), math.floor(y / self.box), math.floor(z / self.box))
        near = self.kept.get(at)
        if near is None:
            middle = (np.array(at) + 0.5) * self.box
            # (a point of the box is at most half its diagonal from the middle, so its nearest is within twice that more)
            within = float(self.tree.query(middle)[0]) + self.box * 3.0 ** 0.5
            near = self.kept[at] = self.pts[self.tree.query_ball_point(middle, within * (1.0 + 1e-9))].tolist()
        q = (x, y, z)
        return min(far, min([math.dist(q, p) for p in near]))


class Sizer:
    """VER-mark7's size callback on top of the engine's own size `lc` (gmsh.model.mesh.setSizeCallback): see the module.
    `inner` - the engine's own callback (the internal route's size law), applied first."""

    def __init__(self, matched: list[dict], rate: float, inner=None):
        self.rate = max(float(rate), 0.05)
        self.inner = inner
        self.fine = [(float(m["target_mm"]), _Near(m["pts_mm"], m["target_mm"])) for m in matched
                     if m.get("surfaces") and m.get("kind") == "finer"]
        self.coarse: dict[int, tuple[float, _Near]] = {}
        for m in matched:
            if m.get("surfaces") and m.get("kind") == "coarser" and len(m.get("rim_mm", ())):
                near = _Near(m["rim_mm"], m["target_mm"])
                for s in m["surfaces"]:
                    self.coarse[int(s)] = (float(m["target_mm"]), near)

    @property
    def active(self) -> bool:
        return bool(self.fine or self.coarse)

    def largest(self) -> float:
        return max([t for t, _n in self.coarse.values()], default=0.0)

    def __call__(self, dim, tag, x, y, z, lc):
        lc = float(lc)
        if self.inner is not None:
            lc = float(self.inner(dim, tag, x, y, z, lc))
        # (past the distance where the size asked has grown to the size there already, the place changes nothing)
        for target, near in self.fine:
            if target < lc:
                lc = min(lc, target + self.rate * near(x, y, z, (lc - target) / self.rate))
        if dim == 2 and int(tag) in self.coarse:
            target, near = self.coarse[int(tag)]
            if lc < target:
                lc = min(target, lc + self.rate * near(x, y, z, (target - lc) / self.rate))
        return lc


def nodes(gmsh) -> np.ndarray:
    """The model's mesh node coordinates by tag (gmsh's units)."""
    ntag, ncoord, _ = gmsh.model.mesh.getNodes()
    X = np.zeros((int(ntag.max()) + 1, 3))
    X[np.asarray(ntag, np.int64)] = np.asarray(ncoord, float).reshape(-1, 3)
    return X


def triangles_of(gmsh, surfaces) -> dict[int, np.ndarray]:
    """{surface: its triangles (node tags)} as meshed."""
    per = {}
    for s in surfaces:
        et, _t, en = gmsh.model.mesh.getElements(2, int(s))
        tt = [np.asarray(en[i], np.int64).reshape(-1, 3) for i, t in enumerate(et) if t == 2]
        per[int(s)] = np.vstack(tt) if tt else np.zeros((0, 3), np.int64)
    return per


def apply(gmsh, spec: Mapping, per: Mapping[int, np.ndarray], h_mm: float, rec: dict, *,
          surfaces: set[int] | None = None, inner=None) -> list[dict]:
    """VER-mark7 in a wall stage: the picked places (spec["marks"]) found on the wall as meshed (`per`), and their sizes
    put on the wall as gmsh's size callback (Sizer, on top of `inner`, the stage's own callback) - MeshSizeMax raised
    to a coarser size asked. Returns the matched places ([] when none lies on the wall's faces: the record says so,
    the wall stays as it was). The caller meshes the wall again."""
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    try:
        X = nodes(gmsh)
        matched = match([m for m in spec.get(PLAN_KEY) or [] if m.get("what") != AS_ONE], per, X, h_mm,
                        surfaces=surfaces)
        sizer = Sizer(matched, ES.EDGE_RATE, inner=inner)
    except Exception as exc:  # noqa: BLE001 - a place not sized keeps the wall as it was, said in the record
        logger.warning("marked faces not sized", exc_info=True)
        rec["marks_why"] = f"the marked faces were not sized ({type(exc).__name__})"
        return []
    rec["marks_found"] = [{"id": m.get("id"), "surfaces": m.get("surfaces"), "before_mm": m.get("before_mm"),
                           "target_mm": m.get("target_mm")} for m in matched]
    if not sizer.active:
        ACTIVE[0] = None
        return []
    if sizer.largest() > 0:
        gmsh.option.setNumber("Mesh.MeshSizeMax", max(float(gmsh.option.getNumber("Mesh.MeshSizeMax")),
                                                      sizer.largest()))
    gmsh.model.mesh.setSizeCallback(sizer)
    ACTIVE[0] = sizer
    return matched


def finest_mm(spec: Mapping, floor: float) -> float:
    """The wall's smallest cell with the engineer's sizes in: the engine's floor, or a size asked finer than it (the
    user's typed size wins over the engine's own minimum)."""
    asked = [float(m["mm"]) for m in spec.get(PLAN_KEY) or [] if m.get("what") == "size" and m.get("mm")]
    return float(min([float(floor), *[a for a in asked if a > 0.0]]))


#: the surfaces whose triangles gmsh put on another member of their compound (this process's wall stage), and the
#: surfaces the model had when the compounds were set (gmsh adds an empty helper surface per compound; never bare)
JOINED: set[int] = set()
BEFORE: set[int] = set()


def compound(gmsh, spec: Mapping, per: Mapping[int, np.ndarray], h_mm: float, rec: dict, *,
             surfaces: set[int] | None = None) -> list[dict]:
    """FACES MESHED AS ONE on the wall (the engineer's mesh_faces_as_one): each AS_ONE mark's gmsh faces found on the
    first wall mesh and set as one compound surface (gmsh.model.mesh.setCompound), so a sliver between them no longer
    forces tiny cells along its curves. Returns the groups set ([] when none has two faces found: the record says so,
    the wall stays as it was). The caller meshes the wall again."""
    asks = [m for m in spec.get(PLAN_KEY) or [] if m.get("what") == AS_ONE]
    if not asks:
        return []
    try:
        found = match(asks, per, nodes(gmsh), h_mm, surfaces=surfaces)
    except Exception as exc:  # noqa: BLE001 - faces not joined keep the wall as it was, said in the record
        logger.warning("faces not set as one", exc_info=True)
        rec["as_one_why"] = f"the faces were not found to mesh as one ({type(exc).__name__})"
        return []
    done = []
    BEFORE.update(int(s) for _d, s in gmsh.model.getEntities(2))
    for g in found:
        tags = sorted({int(s) for s in g.get("surfaces") or []})
        if len(tags) < 2:
            continue
        try:
            gmsh.model.mesh.setCompound(2, tags)
        except Exception:  # noqa: BLE001 - one group gmsh refuses is left as drawn
            logger.warning("compound refused for %s", tags, exc_info=True)
            continue
        done.append({"id": g.get("id"), "surfaces": tags})
        # gmsh puts a compound's triangles on its first surface: the others are covered, never "bare"
        JOINED.update(tags[1:])
    rec["as_one"] = done + [{"id": g.get("id"), "surfaces": list(g.get("surfaces") or []), "not_set": True}
                            for g in found if g.get("id") not in {d["id"] for d in done}]
    return done


def curves_on_lines(gmsh, matched: list[dict]) -> set[int]:
    """The model's curves whose sharp-edge size stands down for a size asked there that is coarser than the cells it
    had (replaces_edge), so the size asked holds: the curves round an asked face, and those lying along an asked edge
    (most of a curve's mesh nodes within half the asked size of the edge's points)."""
    asked = [m for m in matched if m.get("replaces_edge") and m.get("kind") == "finer"]
    out = {abs(int(c)) for m in asked if not m.get("line_m") for s in m["surfaces"]
           for _d, c in gmsh.model.getBoundary([(2, int(s))], combined=False, oriented=False)}
    lines = [(np.asarray(m["pts_mm"], float), float(m["target_mm"])) for m in asked
             if m.get("line_m") and len(m.get("pts_mm", ()))]
    if not lines:
        return out
    for _d, c in gmsh.model.getEntities(1):
        try:
            _tags, xyz, _p = gmsh.model.mesh.getNodes(1, c, includeBoundary=True)
        except Exception:  # noqa: BLE001, S112 - a curve with no nodes is left as it is
            continue
        P = np.asarray(xyz, float).reshape(-1, 3)
        if not len(P):
            continue
        for pts, target in lines:
            if float((_nearest(_tree(pts), pts, P) <= 0.5 * target).mean()) >= COVER_SHARE:
                out.add(int(c))
                break
    return out


#: the stage's sizer once set (one stage per process): a stage that sets its own callback again (the internal wall's
#: gate pass) keeps the marked sizes on top of it (over)
ACTIVE: list = [None]


def over(cb):
    """`cb` with the stage's marked sizes on top (cb itself when none were set)."""
    s = ACTIVE[0]
    if s is None:
        return cb
    import copy
    t = copy.copy(s)
    t.inner = cb
    return t


def built(matched: list[dict], per: Mapping[int, np.ndarray], X: np.ndarray) -> list[dict]:
    """The record of each picked place on the wall meshed again: its faces, the cells before and the cells built
    there (median edge, mm) - the stage's own measure, beside the report's on the finished mesh."""
    out = []
    for m in matched:
        r = {k: m.get(k) for k in ("id", "what", "surfaces", "before_mm", "target_mm", "kind")}
        hit = [s for s in m.get("surfaces") or () if s in per and len(per[s])]
        if hit:
            T = np.vstack([per[s] for s in hit])
            if m.get("line_m") and len(m.get("pts_mm", ())) and m.get("target_mm"):
                # a band along an edge is measured along the edge: the triangles within its own size of the line
                pts = np.asarray(m["pts_mm"], float)
                near = _nearest(_tree(pts), pts, X[T].mean(axis=1)) <= float(m["target_mm"])
                T = T[near] if near.any() else T
            r["built_mm"] = float(np.median(_edges(X, T)))
        else:
            r["why"] = "the place was not found on the wall's faces"
        out.append(r)
    return out


__all__ = ["COVER_SHARE", "MAX_POINTS", "NEAR_SHARE", "PLAN_KEY", "RULE", "Sizer", "built",
           "match"]
