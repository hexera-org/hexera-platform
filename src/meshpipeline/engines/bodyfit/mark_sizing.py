# Responsibility: A SIZE IN MM ON A FACE, ALONG AN EDGE OR FACES MESHED AS ONE, ON THE HEX-CORE / BODY-FITTED ENGINE (docs/RULES.md VER-mark7): the place carried in the plan (Opus's face sizes, engineer/routes/hexcore._write_marks), the wall's own CAD faces that lie on it found on the first wall mesh (match), and the wall meshed again with the size held there, finer or coarser than the stage's own rules, growing back to the wall's cells round it at the wall's rate (Sizer) - every other face as it was.
# Boundaries: pure numpy beside gmsh's own calls; it reads the picked places cfd_picked resolved (picked_<n>.stl, metres) and the plan; it chooses no engine and tells nothing itself - the driver's ask lines say what was planned and cfd_requirements' report measures what was built there (CFDREQ-35).
# Collaborates with: engineer/routes/hexcore._write_marks (the marks in the plan), engines/bodyfit/bodyfit_mesh.surface and internal_mesh.surface (match + sizer), engines/cfd_picked (resolve / framed / measure).
"""A SIZE ON A PICKED FACE, ON THE BODY-FITTED ENGINE (VER-mark7).

The engine meshes the wall on the CAD's own faces (gmsh). A face picked on the finished mesh is found among them by
where it lies: the first wall mesh's triangles on a gmsh face are tested against points spread over the picked
triangles; a face whose triangles mostly lie on them is the picked face. The wall is then meshed again with a size
callback on top of the engine's own sizes:

- ON A FACE OR EDGE SIZED BY NAME, THAT SIZE (holes sized by name were built at our own 24 cells a turn): the
  stage's rules (cells round a curve, at sharp and thin edges, across a passage, the wall cell) size only what nobody sized,
  so they stand down on it, finer or coarser. What is finer beside it still grows into it at the wall's rate: another size
  asked, or a neighbour's own (beside), and the record says which;
- everywhere else min(engine size, target + rate x distance to it), growing back to the engine's cells (no jump at its edge).

Every size is Opus's own, in mm (the plan's marks carry "what": "size" with "mm", or AS_ONE).
"""
from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from meshpipeline.engines.cell_size import on_surface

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
        rec: dict[str, Any] = {"id": m.get("id"), "surfaces": [], "what": m.get("what")}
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
                # A SIZE ALONG AN EDGE: matched on the faces either side, held along the edge's own points only
                line = np.asarray(m["line_m"], float).reshape(-1, 3) * 1000.0
                rec["pts_mm"], rec["line_m"], rec["edge"] = line, True, m.get("edge")
                near_line = _nearest(_tree(line), line, X[T].mean(axis=1)) <= max(2.0 * target, tol)
                if near_line.any():
                    rec["before_mm"] = float(np.median(_edges(X, T[near_line])))
                    rec["kind"] = "finer" if target < rec["before_mm"] else "coarser"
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
@dataclass
class Own:
    """The wall stage's own rules, which size what nobody sized: its sharp curves (`rows`), the wall cell `h_mm` (`local`: a
    curve's own, `law`: a point's own inside a part), the points round a turn, the smallest cell, the sharp edges' scale."""
    h_mm: float
    rows: list[dict] = field(default_factory=list)
    points: int = 0
    floor: float = 0.0
    scale: float = 1.0
    local: Any = None
    law: Any = None


def curves_of(gmsh, m: Mapping[str, Any]) -> set[int]:
    """The model's curves round a face sized by name, or the ones an edge sized by name lies along."""
    if not m.get("line_m"):
        return {abs(int(c)) for s in m.get("surfaces") or () for _d, c in gmsh.model.getBoundary([(2, int(s))], combined=False,
                                                                                                 oriented=False)}
    line = np.asarray(m.get("pts_mm"), float).reshape(-1, 3)
    if not m.get("edge") or len(line) < 2:           # (a formula's points: a band on the faces, no edge of the part)
        return set()
    tree, off = _tree(line), {}
    for c in {abs(int(c)) for s in m.get("surfaces") or () for _d, c in gmsh.model.getBoundary([(2, int(s))], combined=False,
                                                                                               oriented=False)}:
        lo, hi = gmsh.model.getParametrizationBounds(1, c)
        P = np.asarray(gmsh.model.getValue(1, c, list(np.linspace(float(lo[0]), float(hi[0]), 21))), float).reshape(-1, 3)
        k = np.asarray([int(tree.query(q)[1]) if tree is not None else int(np.linalg.norm(line - q, axis=1).argmin()) for q in P])
        # (to the pieces of the line either side of its nearest point: a curve drawn beside the edge stays its distance off)
        d = np.minimum(_to_piece(P, line[np.maximum(k - 1, 0)], line[k]), _to_piece(P, line[k], line[np.minimum(k + 1, len(line) - 1)]))
        off[c] = float(np.quantile(d, 0.9))
    if not off:
        return set()
    length = float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())
    near = 2.0 * min(off.values()) + 1e-3 * length
    return {c for c, d in off.items() if d <= near} if min(off.values()) <= NEAR_SHARE * float(m["target_mm"]) else set()


def _to_piece(P: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    t = np.clip(((P - a) * ab).sum(axis=1) / np.maximum((ab * ab).sum(axis=1), 1e-30), 0.0, 1.0)
    return np.linalg.norm(P - a - t[:, None] * ab, axis=1)


class Sizer:
    """The size callback on top of the engine's own size `lc` (gmsh.model.mesh.setSizeCallback): see the module. `inner`: the
    engine's own callback (the internal route's size law), applied first."""

    def __init__(self, matched: list[dict], rate: float, inner=None):
        self.rate = max(float(rate), 0.05)
        self.inner = inner
        #: every size asked and the places it is held at; what is held by name, faces, curves and corners alike; and the
        #: rules' own finer places beside those (beside)
        self.asks: list[tuple[str, float, np.ndarray, Any, _Near]] = []
        self.held: dict[tuple[int, int], tuple[float, str]] = {}
        self.edges: set[tuple[int, int]] = set()
        #: the wall's own largest cell, where a coarser size asked raised gmsh's (apply): what nobody sized comes back to it
        self.most = math.inf
        self.near: list[tuple[str, float, np.ndarray, Any, _Near]] = []
        for m in matched:
            if m.get("surfaces") and m.get("target_mm"):
                self.ask(m["id"], float(m["target_mm"]), m["pts_mm"])

    @property
    def active(self) -> bool:
        return bool(self.asks)

    def ask(self, name: Any, target: float, pts: np.ndarray) -> None:
        P = np.asarray(pts, float).reshape(-1, 3)
        self.asks.append((f"asked:{name}", float(target), P, _tree(P), _Near(P, float(target))))

    def hold(self, gmsh, name: Any, target: float, *, surfaces: Iterable[int] = (), curves: Iterable[int] = (), by_name: bool = False,
             again: bool = False) -> None:
        """These faces, their curves and corners are `target` now (`curves` alone and `by_name`: an edge sized by name). Where two
        meet, the finer; `again`: a later word on the same place, whatever was held there."""
        cs = {int(c) for c in curves}
        at = [(2, int(s)) for s in surfaces] + [(1, c) for c in cs] + \
             [(0, abs(int(v))) for c in cs for _d, v in gmsh.model.getBoundary([(1, c)], combined=False, oriented=False)]
        for key in at:
            was = None if again and key[0] == 2 else self.held.get(key)
            self.held[key] = min((float(target), f"asked:{name}"), was) if was else (float(target), f"asked:{name}")
            if by_name:
                self.edges.add(key)

    def beside(self, places: Iterable[tuple[str, float, np.ndarray]]) -> None:
        """The rules' own finer places (size_rules.beside) that reach what is held: the rest are left out."""
        at = [a[2] for a in self.asks if len(a[2])]
        most, tree = self.largest(), _tree(np.vstack(at)) if at else None
        for what, size, xyz in places:
            if size < most and len(xyz) and tree is not None:
                P = xyz[size + self.rate * tree.query(xyz)[0] < most]
                if len(P):
                    self.near.append((what, float(size), P, _tree(P), _Near(P, float(size))))

    def largest(self) -> float:
        return max((mm for mm, _n in self.held.values()), default=0.0)

    def grown(self, q: np.ndarray, *, near: bool) -> list[tuple[str, np.ndarray]]:
        """What each size asked, and with `near` each finer place beside, comes to at these points."""
        return [(what, size + self.rate * _nearest(tree, pts, q)) for what, size, pts, tree, _o in [*self.asks, *(self.near if near else ())]]

    def finer_than(self, gmsh) -> Any:
        """Whether a size asked is finer than `mm` anywhere on a curve."""
        def on(c: int, mm: float) -> bool:
            q = np.asarray(gmsh.model.mesh.getNodes(1, int(c), True)[1], float).reshape(-1, 3)
            return bool(len(q)) and min(float(s.min()) for _w, s in self.grown(q, near=False)) < mm
        return on

    def __call__(self, dim, tag, x, y, z, lc):
        key = (int(dim), int(tag))
        held = self.held.get(key)
        lc = held[0] if held is not None else float(lc) if self.inner is None else float(self.inner(dim, tag, x, y, z, float(lc)))
        if held is None and lc > self.most:
            lc = min(lc, max([self.most, *(size - self.rate * off(x, y, z, (size - self.most) / self.rate)
                                           for _w, size, _p, _t, off in self.asks if size > self.most)]))
        # (past the distance where a size has grown to the size there already, its place changes nothing; an edge sized by name is
        # that size: only another size asked beside it is finer there)
        for _w, size, _pts, _tree_of, off in [*self.asks, *(self.near if held is not None and key not in self.edges else ())]:
            if size < lc:
                lc = min(lc, size + self.rate * off(x, y, z, (lc - size) / self.rate))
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


def apply(gmsh, spec: Mapping, per: Mapping[int, np.ndarray], own: Own, rec: dict, *,
          surfaces: set[int] | None = None, inner=None) -> list[dict]:
    """VER-mark7 in a wall stage: the picked places (spec["marks"]) found on the wall as meshed (`per`), and their sizes
    put on the wall as gmsh's size callback (Sizer, on top of `inner`, the stage's own callback) - MeshSizeMax raised
    to a coarser size asked, and the sharp curves left to the stage's own rule in own.rows. Returns the matched places ([]
    when none lies on the wall's faces: the record says so, the wall stays as it was). The caller meshes the wall again."""
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    from meshpipeline.engines.bodyfit import size_rules as SR
    from meshpipeline.engines.bodyfit import wall_spot as WS
    try:
        X = nodes(gmsh)
        matched = match([m for m in spec.get(PLAN_KEY) or [] if m.get("what") != AS_ONE], per, X, own.h_mm,
                        surfaces=surfaces)
        sizer, faces, edges = Sizer(matched, ES.EDGE_RATE, inner=inner), set(), set()
        for m in matched:
            if not (m.get("surfaces") and m.get("target_mm")):
                continue
            m["curves"] = sorted(curves_of(gmsh, m))
            if m.get("line_m"):
                edges |= set(m["curves"])
            else:
                faces |= {int(s) for s in m["surfaces"]}
                sizer.hold(gmsh, m["id"], m["target_mm"], surfaces=m["surfaces"], curves=m["curves"])
        for m in matched:                                       # (an edge's own name is closer to it than its face's)
            if m.get("line_m") and m.get("curves"):
                for c in m["curves"]:
                    sizer.held.pop((1, c), None)
                sizer.hold(gmsh, m["id"], m["target_mm"], curves=m["curves"], by_name=True)
        rows = ES.past_the_named(gmsh, own.rows, faces, edges)
        if handed := sorted({int(r["curve"]) for r in own.rows if r not in rows}):
            rec["edges_handed_to_marks"] = handed
        own.rows = rows
        if sizer.held:
            sizer.beside(SR.beside(gmsh, per, X, own, faces, {c for m in matched for c in m.get("curves") or ()}))
        for f in spec.get(WS.FIXES) or []:                      # (Opus's own fix of a face is the later word there)
            on = WS.named(gmsh, f) if f.get("size_mm") else []
            if on:
                refix(gmsh, sizer, f, on)
    except Exception as exc:  # noqa: BLE001 - a place not sized keeps the wall as it was, said in the record
        logger.warning("marked faces not sized", exc_info=True)
        rec["marks_why"] = f"the marked faces were not sized ({type(exc).__name__})"
        return []
    rec["marks_found"] = [{"id": m.get("id"), "surfaces": m.get("surfaces"), "before_mm": m.get("before_mm"),
                           "target_mm": m.get("target_mm")} for m in matched]
    if not sizer.active:
        ACTIVE[0] = None
        return []
    from meshpipeline.engines.gmsh import circle_minimum as CM
    CM.give_way(gmsh, {c: mm for (d, c), (mm, _n) in sizer.held.items() if d == 1}, meshed=True, finer=sizer.finer_than(gmsh))
    if sizer.largest() > (most := float(gmsh.option.getNumber("Mesh.MeshSizeMax"))):
        # (22 Dec, a plate asked at 2 mm with one hole at 5: gmsh's largest cell was raised for the hole, and the whole plate
        # came out at 2.7)
        sizer.most = most
        gmsh.option.setNumber("Mesh.MeshSizeMax", sizer.largest())
    gmsh.model.mesh.setSizeCallback(sizer)
    ACTIVE[0] = sizer
    return matched


def refix(gmsh, sizer: Sizer | None, fix: Mapping[str, Any], faces: list[int]) -> None:
    """A face Opus meshes again at another size after a stop (wall_spot): that size is held there from now on."""
    if sizer is None or not fix.get("size_mm") or not faces:
        return
    size = float(fix["size_mm"])
    X = np.vstack([np.asarray(gmsh.model.mesh.getNodes(2, int(s), includeBoundary=True)[1], float).reshape(-1, 3) for s in faces])
    if len(X):
        sizer.ask(fix.get("id"), size, X)
    sizer.hold(gmsh, fix.get("id"), size, surfaces=faces, again=True,
               curves={abs(int(c)) for s in faces for _d, c in gmsh.model.getBoundary([(2, int(s))], combined=False, oriented=False)})


def finest_mm(spec: Mapping, floor: float) -> float:
    """The wall's smallest cell with the engineer's sizes in: the engine's floor, or a size asked finer than it (the
    user's typed size wins over the engine's own minimum)."""
    asked = [float(m["mm"]) for m in spec.get(PLAN_KEY) or [] if m.get("what") == "size" and m.get("mm")]
    asked += [float(r.get("m") or 0.0) * 1000.0 for r in spec.get("regions") or []]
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


def nodes_held(gmsh) -> np.ndarray:
    """The mesh nodes on the faces this wall stage sized by name."""
    s = ACTIVE[0]
    faces = [t for d, t in s.held if d == 2] if s is not None else []
    got = [np.asarray(gmsh.model.mesh.getNodes(2, t, includeBoundary=True)[0], np.int64) for t in faces]
    return np.unique(np.concatenate(got)) if got else np.zeros(0, np.int64)


def built(matched: list[dict], per: Mapping[int, np.ndarray], X: np.ndarray, gmsh=None) -> list[dict]:
    """The record of each picked place on the wall meshed again: its faces, the cells before and the cells built
    there (the middle size by area, mm; an edge sized by name: along itself) - the stage's own measure, beside the report's on the finished mesh."""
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
            r["built_mm"] = on_surface(X, T)
            line = [np.asarray(gmsh.model.mesh.getElementsByType(1, int(c))[1], np.int64).reshape(-1, 2) for c in m["curves"]] \
                if gmsh is not None and m.get("line_m") and m.get("curves") else []
            if any(map(len, line)):
                e = np.vstack(line)
                r["built_mm"] = float(np.median(np.linalg.norm(X[e[:, 0]] - X[e[:, 1]], axis=1)))
        else:
            r["why"] = "the place was not found on the wall's faces"
        out.append(r)
    return out


__all__ = ["COVER_SHARE", "MAX_POINTS", "NEAR_SHARE", "PLAN_KEY", "RULE", "Own", "Sizer", "built", "curves_of",
           "match", "refix"]
