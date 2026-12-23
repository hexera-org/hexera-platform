# Responsibility: THE CLOSED SURFACE A FLOW MESHER IS HANDED, MEASURED BEFORE THE MESHER STARTS (Areen, 22 Dec: code measures,
#   Opus decides). A hole of 8 mm in a pipe's wall was noticed by nobody: snappyHexMesh filled the pipe's metal through it and
#   the build came back sound. What is wrong on the fluid's own boundary is told with every place, its size in mm, how many,
#   the patch and the CAD face, and stops the build where the mesher would go through it; what to do about it is Opus's.
# Owns: which triangles bound the fluid (fluid_side: walked round every edge from a point in it, so the far side of a part's
#   metal and a mouth, where lid, bore and rim meet, are no fault), the holes with their size (holes), the stop (stopped).
#   A cell-wide hole stops every mesher; what is smaller, and triangles that cross or fold, stop only a mesher that fills the
#   surface (Netgen) and are told with the build on the others, whose finished mesh is measured against the CAD.
# Boundaries: it mends nothing and gives no advice. What two bodies do to each other as they are drawn (touch along an edge,
#   run through each other) leaves each of them closed: told with the build, no stop.
# Collaborates with: engineer/surface_fix.py (Skin and faults: the one measure of a surface's triangles), engineer/foam_spot.py
#   (the stop's record), engineer/routes/foam_cfd.py and passage_cfd.py (the builds that ask).
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engineer import foam_spot as FS
from meshpipeline.engineer import surface_fix as SF

#: the stop's kind
KIND = "surface"
#: how the error of a build stopped here begins
SAID = "the surface given to the mesher has "
#: what was measured, beside the build
FILE = "surface_check.json"
#: a sheet that ends on another: what its places are called
STANDS = "a sheet standing on the surface: edges with more than two triangles"
#: where in a triangle a line of sight is aimed at: off every line of symmetry, so it goes through no edge
_AIM = np.array([0.4142, 0.3178, 0.2680])


@dataclass(frozen=True)
class Side:
    """The fluid's own boundary among the triangles: its skin, whether it is one with the other side of itself (a leak: the
    fluid runs through a hole), and the space it encloses, mm3 (None: it leaks, or the fluid is outside)."""
    skin: SF.Skin
    leaks: bool
    volume_mm3: float | None


def from_files(files: dict[str, Path]) -> SF.Skin:
    """One surface of several files, each its own patch, or ("") of one file whose solids are the patches (metres in, mm out):
    a rim two patches share is one row of nodes."""
    from meshpipeline.cad.stl_io import is_ascii_stl, read_binary_corners, read_stl_solids
    got: dict[str, np.ndarray] = {}
    for name, f in files.items():
        solids = read_stl_solids(Path(f)) if is_ascii_stl(Path(f)) else {"": read_binary_corners(Path(f))}
        for k, v in solids.items():
            got[name or k] = np.concatenate([got.get(name or k, np.zeros((0, 3, 3))), np.asarray(v, float).reshape(-1, 3, 3)])
    return SF.skin_of({k: v for k, v in got.items() if len(v)})


def of_triangles(cad: str | Path) -> bool:
    """Whether the part came as triangles, not as CAD."""
    from meshpipeline.cad.internal_surface import is_cad
    return bool(str(cad or "")) and not is_cad(cad)


def stopped(r: Any) -> bool:
    """Whether a build ended here, its stop already written."""
    return not r.ok and str(r.error or "").startswith(SAID)


# ------------------------------------------------------------------------------------------------- the fluid's side
def _shells(s: SF.Skin) -> np.ndarray:
    """(the shell each side of each triangle is on: [triangle, 0 its front | 1 its back]). Round every edge the triangles are
    put in order; the space between two neighbours is seen by the one's side and the other's. At an edge with one triangle
    only, its front sees its back."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    T, m = s.T, len(s.T)
    a, b, c = (np.concatenate([T[:, i], T[:, (i + 1) % 3], T[:, (i + 2) % 3]]) for i in range(3))
    tri = np.tile(np.arange(m), 3)
    _u, n, e = SF._edges(T)
    along = a < b
    lo, hi = np.where(along, a, b), np.where(along, b, a)
    d = s.P[hi] - s.P[lo]
    d /= np.maximum(np.linalg.norm(d, axis=1), 1e-300)[:, None]
    w = s.P[c] - s.P[lo]
    w -= (w * d).sum(axis=1)[:, None] * d
    w /= np.maximum(np.linalg.norm(w, axis=1), 1e-300)[:, None]
    first = np.full(len(n), -1)
    order = np.argsort(e, kind="stable")
    start = np.concatenate([[0], np.cumsum(n)])
    first = order[start[:-1]]
    u = w[first[e]]
    v = np.cross(d, u)
    ang = np.arctan2((w * v).sum(axis=1), (w * u).sum(axis=1))
    ang = np.where(np.arange(len(e)) == first[e], 0.0, np.where(ang < 0, ang + 2 * np.pi, ang))
    order = np.lexsort((tri, ang, e))
    nxt = np.empty(len(order), dtype=np.int64)
    nxt[:-1] = order[1:]
    last = start[1:] - 1
    nxt[last] = order[start[:-1]]
    up = 2 * tri[order] + np.where(along[order], 0, 1)          # (the side looking on round the edge)
    down = 2 * tri[nxt] + np.where(along[nxt], 1, 0)            # (the next one's side looking back at it)
    _k, lab = connected_components(coo_matrix((np.ones(len(up), np.int8), (up, down)), shape=(2 * m, 2 * m)), directed=False)
    return lab.reshape(m, 2)


class _Eye:
    """What a line meets of some triangles, by VTK's cell locator."""

    def __init__(self, C: np.ndarray):
        import pyvista as pv
        import vtk
        n = len(C)
        self.vtk, self.N = vtk, np.cross(C[:, 1] - C[:, 0], C[:, 2] - C[:, 0])
        self.on = pv.PolyData(C.reshape(-1, 3), np.column_stack([np.full(n, 3), np.arange(3 * n).reshape(-1, 3)]).ravel())
        self.find = vtk.vtkStaticCellLocator()
        self.find.SetDataSet(self.on)
        self.find.BuildLocator()

    def meets(self, p: np.ndarray, q: np.ndarray) -> tuple[int, float] | None:
        """(the first triangle between p and q, how much of the way it lies)."""
        t, sub, cell = self.vtk.reference(0.0), self.vtk.reference(0), self.vtk.reference(-1)
        if not self.find.IntersectWithLine(p, q, 0.0, t, [0.0] * 3, [0.0] * 3, sub, cell) or int(cell) < 0:
            return None
        return int(cell), float(t)

    def nearest(self, p: np.ndarray) -> int:
        """The triangle nearest to a point."""
        cell, sub, d2 = self.vtk.reference(-1), self.vtk.reference(0), self.vtk.reference(0.0)
        self.find.FindClosestPoint(p, [0.0] * 3, cell, sub, d2)
        return int(cell)

    def first(self, p: np.ndarray, aim: np.ndarray) -> tuple[int, int] | None:
        """(the triangle, its side) a line from p through `aim` meets first."""
        d = aim - p
        got = self.meets(p, p + 1.001 * d)
        return (got[0], 0 if float(self.N[got[0]] @ d) < 0 else 1) if got else None


def fluid_side(s: SF.Skin, seed_mm: np.ndarray | None) -> Side:
    """The triangles that bound the fluid. `seed_mm`: a point in it; None: the fluid is all round the part."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    lab, C = _shells(s), s.P[s.T]
    m, (u, _n, e) = len(s.T), SF._edges(s.T)
    _k, of_ = connected_components(coo_matrix((np.ones(3 * m), (np.tile(np.arange(m), 3), m + e)), shape=(m + len(u),) * 2), directed=False)
    _u, sheet = np.unique(of_[:m], return_inverse=True)
    k = len(_u)
    of = np.split(np.argsort(sheet, kind="stable"), np.cumsum(np.bincount(sheet, minlength=k))[:-1])
    lo, hi = (np.array([f(C[mine], axis=(0, 1)) for mine in of]) for f in (np.min, np.max))
    area = np.linalg.norm(np.cross(C[:, 1] - C[:, 0], C[:, 2] - C[:, 0]), axis=1)
    big = [int(mine[area[mine].argmax()]) for mine in of]
    far = s.P.max(axis=0) + s.diag * np.array([1.0, 1.31, 1.73])

    eyes: dict[int, _Eye] = {}

    def seen(i: int, p: np.ndarray) -> int:
        """The shell of sheet i a point sees."""
        eye = eyes[i] if i in eyes else eyes.setdefault(i, _Eye(C[of[i]]))
        got = eye.first(p, _AIM @ C[big[i]])
        return int(lab[of[i][got[0]], got[1]]) if got else -1
    out = [seen(i, far) for i in range(k)]

    home = list(out)
    if seed_mm is not None:
        at = np.asarray(seed_mm, float)
        for i in np.flatnonzero(((lo < at) & (at < hi)).all(axis=1)):
            home[i] = seen(int(i), at)
    away = np.array(home) != np.array(out)

    def beside(i: int) -> bool:
        """Whether some of this sheet is in the fluid: no other sheet stands between the two."""
        mine = of[i]
        ends = {int(mine[g(C[mine, :, x].min(axis=1))]) for x in range(3) for g in (np.argmin, np.argmax)}
        for q in (_AIM @ C[t] for t in (big[i], *ends)):
            boxed = ((lo < q) & (q < hi)).all(axis=1)
            boxed[i] = False
            # (outside a sheet's box a point sees its outer shell)
            if not (away & ~boxed)[np.arange(k) != i].any() and all(seen(int(j), q) == home[j] for j in np.flatnonzero(boxed)):
                return True
        return False
    near = [k == 1 or beside(i) for i in range(k)]
    # (a leak of one sheet joins its shells: then every one of its triangles is the fluid's)
    shells = np.array([home[i] for i in range(k) if near[i]], dtype=np.int64)
    front, back = np.isin(lab[:, 0], shells), np.isin(lab[:, 1], shells)
    on = front | back
    leaks = bool((front & back).any())
    vol = None
    if seed_mm is not None and not leaks and on.any():
        X = C - s.P[0]
        each = np.einsum("ij,ij->i", X[:, 0], np.cross(X[:, 1], X[:, 2])) / 6
        vol = float((each * (back.astype(float) - front)).sum())
        vol = vol if vol > 0 else None
    return Side(replace(s, T=s.T[on], L=s.L[on]), leaks, vol)


# ------------------------------------------------------------------------------------------------- what is wrong on it
def _across(P: np.ndarray) -> list[float]:
    """How long and how wide a set of places is, mm."""
    X = P - P.mean(axis=0)
    ax = np.linalg.svd(X, full_matrices=False)[2] if len(X) > 1 else np.eye(3)
    got = np.sort(np.ptp(X @ ax.T, axis=0))[::-1]
    return [float(f"{v:.4g}") for v in (*got, 0.0, 0.0)[:2]]


#: the most points of one place looked from
_LOOKS = 200


def _goes_through(s: SF.Skin, edges: np.ndarray, side: np.ndarray, cell: float, eye: _Eye) -> bool:
    """Whether a cell of this size goes through the hole these open edges bound, from any of them: from the edge over the hole and
    down, a cell's length ahead and half of one to each side, nothing stands in the way. Edges that only are not joined to
    what they lie on, and a gap narrower than the cell, let nothing through. `side`: each edge's own triangle."""
    pick = np.linspace(0, len(edges) - 1, min(len(edges), _LOOKS)).astype(int)
    for (a, b), t in zip(s.P[edges[pick]], s.T[side[pick]], strict=True):
        p, C = (a + b) / 2, s.P[t]
        along, n = (b - a) / (np.linalg.norm(b - a) or 1.0), np.cross(C[1] - C[0], C[2] - C[0])
        n /= np.linalg.norm(n) or 1.0
        ahead = np.cross(along, n)
        back = float((C.mean(axis=0) - p) @ ahead)
        ahead, p = (-ahead, p + 1e-3 * back * ahead) if back > 0 else (ahead, p + 1e-3 * back * ahead)       # (just on the triangle)
        ends = [p + cell * ahead, p + cell / 2 * (ahead + along), p + cell / 2 * (ahead - along)]
        high = []
        for up in (n, -n):          # (half way to what stands over the edge, no higher than half a cell)
            over = eye.meets(p + 1e-6 * cell * up, p + cell * up)
            high.append(0.5 * cell * min(1.0, over[1] if over else 1.0) * up)
        if all(eye.meets(p + h, q + h) is None for h in high for q in ends) \
                and all(eye.meets(q + high[0], q + high[1]) is None for q in ends):
            return True
    return False


def _patches(s: SF.Skin, nodes: np.ndarray) -> list[str]:
    """The patches whose triangles have an edge between these nodes."""
    order, start = _on_node(s)
    tris, times = np.unique(np.concatenate([order[start[n]:start[n + 1]] for n in nodes]) // 3, return_counts=True)
    return [s.names[i] for i in np.unique(s.L[tris[times >= 2]])]


def _on_node(s: SF.Skin) -> tuple[np.ndarray, np.ndarray]:
    """Which corners of the triangles are on each node: (the corners in order of their node, where each node's begin).
    Worked out once for a surface and kept with it: there may be thousands of places."""
    if "on_node" not in s.__dict__:
        at = s.T.ravel()
        s.__dict__["on_node"] = (np.argsort(at, kind="stable"), np.concatenate([[0], np.cumsum(np.bincount(at, minlength=len(s.P)))]))
    got: tuple[np.ndarray, np.ndarray] = s.__dict__["on_node"]
    return got


def _lids(s: SF.Skin, e: np.ndarray, n: int, wall: str) -> np.ndarray:
    """Which edges an opening's lid ends on (one triangle of it there): the mouth, where lid, bore and rim meet."""
    ends = np.zeros(n, dtype=bool)
    for i, name in enumerate(s.names):
        if name != wall:
            ends |= np.bincount(e[np.tile(s.L == i, 3)], minlength=n) == 1
    return ends


def places(s: SF.Skin, wall: str = "", cell_mm: float | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(every fault of this boundary, the largest first: {what, at_mm, size_mm [long, wide], edges or pairs, patches, points}, a
    hole with goes_through: whether a cell of `cell_mm` does, always when no cell is known; the places where bodies touch or
    run through each other as they are drawn)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    u, n, e = SF._edges(s.T)
    ends = _lids(s, e, len(u), wall if wall in s.names else s.names[0])
    _k, body = connected_components(coo_matrix((np.ones(3 * len(s.T)), (s.T.ravel(), np.roll(s.T, -1, axis=1).ravel())),
                                               shape=(len(s.P), len(s.P))), directed=False)
    open_ = np.bincount(body[u[n == 1][:, 0]], minlength=_k) > 0 if len(u) else np.zeros(_k, bool)

    first = np.full(len(u), -1)
    first[e] = np.tile(np.arange(len(s.T)), 3)

    def rows(what: str, some_: np.ndarray, unit: str) -> list[dict[str, Any]]:
        E, side = u[some_], first[some_]
        if not len(E):
            return []
        some, idx = np.unique(E, return_inverse=True)
        idx = idx.reshape(-1, 2)
        k, of = connected_components(coo_matrix((np.ones(len(idx)), (idx[:, 0], idx[:, 1])), shape=(len(some),) * 2), directed=False)
        order = np.argsort(of, kind="stable")
        on = np.split(order, np.cumsum(np.bincount(of, minlength=k))[:-1])
        mine = of[idx[:, 0]]
        each = np.split(np.argsort(mine, kind="stable"), np.cumsum(np.bincount(mine, minlength=k))[:-1])
        got = [(on_, m, _across(s.P[some[on_]])) for on_, m in zip(on, each, strict=True)]
        got.sort(key=lambda r: -r[2][0])
        return [{"what": what, "at_mm": [round(float(v), 4) for v in (s.P[some[on_]].min(axis=0) + s.P[some[on_]].max(axis=0)) / 2],
                 "size_mm": size, unit: len(m), "patches": _patches(s, some[on_]),
                 "points": s.P[E[m]].mean(axis=1), "_edges": E[m], "_side": side[m]}
                for on_, m, size in got]
    holes = rows("a hole or a gap: edges with one triangle only", n == 1, "edges")
    # (a hole no longer than a cell lets none through, whatever its shape)
    long = [h for h in holes if cell_mm and h["size_mm"][0] > cell_mm]
    eye = _Eye(s.P[s.T]) if long else None
    for h in holes:
        edges, side = h.pop("_edges"), h.pop("_side")
        h["goes_through"] = not cell_mm or (eye is not None and any(h is x for x in long)
                                            and _goes_through(s, edges, side, float(cell_mm), eye))
    # (an odd number: a sheet ends there. Where a patch ends it is a lid on the wall; an even number is two bodies touching)
    odd, even = (n > 2) & (n % 2 == 1) & ~ends, (n > 2) & (n % 2 == 0) & ~ends
    stand = rows(STANDS, odd, "edges")
    drawn = rows("bodies that touch along an edge", even, "edges")
    out = holes + stand
    for r in SF.faults(s, rims=True):
        if "pass through" in r["what"]:
            two = s.T[r["pairs"]]
            apart = body[two[:, 0, 0]] != body[two[:, 1, 0]]
            apart &= ~open_[body[two[:, 0, 0]]] & ~open_[body[two[:, 1, 0]]]
            for some, to, what in ((~apart, out, "triangles that pass through each other"), (apart, drawn, "bodies that run through each other")):
                if some.any():
                    to += _spots(s, r["at"][some], what, "pairs", two[some])
        elif "folds" in r["what"]:
            out += _spots(s, r["at"], "two neighbours folded onto each other, face to face", "edges", None)
    for x in (*stand, *drawn):
        x.pop("_edges", None), x.pop("_side", None)
    return out, drawn


def _spots(s: SF.Skin, at: np.ndarray, what: str, unit: str, two: np.ndarray | None) -> list[dict[str, Any]]:
    """Places that lie within a triangle's own size of each other, as one."""
    from scipy.spatial import cKDTree
    out: list[dict[str, Any]] = []
    for place, on in PLACES.rows(at, 2.0 * SF.edge_at(s, at) or s.diag * 1e-6):
        nodes = np.unique(two[on]) if two is not None else s.T[cKDTree(s.P[s.T].mean(axis=1)).query(at[on[:1]])[1]].ravel()
        out.append({"what": what, "at_mm": place["at_mm"], "size_mm": _across(s.P[nodes] if two is not None else at[on]), unit: int(place["how_many"]),
                    "points": at[on],
                    "patches": _patches(s, nodes)})
    return out


def words(rows: list[dict[str, Any]]) -> str:
    """The faults in one line: each kind with how many places, and the largest with its size and place."""
    said = []
    for what in dict.fromkeys(r["what"] for r in rows):
        mine = [r for r in rows if r["what"] == what]
        r = mine[0]
        said.append(f"{len(mine)} place{'s' if len(mine) > 1 else ''} with {what} ({'the largest ' if len(mine) > 1 else ''}"
                    f"{r['size_mm'][0]:g} x {r['size_mm'][1]:g} mm, {r.get('edges') or r.get('pairs')} "
                    f"{'edges' if r.get('edges') else 'pairs'}, at ({', '.join(f'{v:.4g}' for v in r['at_mm'])}) mm"
                    + (f", on {', '.join(r['patches'])}" if r.get("patches") else "") + ")")
    return "; ".join(said)


def measure(s: SF.Skin, seed_mm: np.ndarray | None, wall: str = "", cell_mm: float | None = None) -> dict[str, Any]:
    """{faults, as_drawn, fluid_mm3, triangles}: everything of the surface a mesher is about to read (places)."""
    side = fluid_side(s, seed_mm)
    out, drawn = places(side.skin, wall, cell_mm)
    return {"triangles": int(len(s.T)), "triangles_on_the_fluid": int(len(side.skin.T)), "faults": out, "as_drawn": drawn,
            "fluid_mm3": side.volume_mm3 if not any(x.get("goes_through") for x in out) else None, "leaks": side.leaks}


# ------------------------------------------------------------------------------------------------- the stop
def same_in(rows: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> bool:
    """Whether every one of these faults is in the file as the user gave it (its middle within its own size of one there)."""
    return all(any(r["what"] == t["what"] and np.linalg.norm(np.subtract(r["at_mm"], t["at_mm"])) <= max(*r["size_mm"], *t["size_mm"])
                   for t in theirs) for r in rows)


def before(out: Path, handed: tuple[dict[str, Path], str, Any], scene_dir: Path, *, cell_mm: float | None,
           controls: list[dict[str, Any]], uploaded: bool, fills: bool, applied: list[dict[str, Any]], notes: list[str], refused: str = "") -> str:
    """The surface measured before its mesher starts: "" when it may, else why the build stops here, its stop written beside it.
    `handed`: ({patch: file}, the wall's name, a point in the fluid, mm). WHAT STOPS IT: a hole a cell of this build goes through;
    on a mesher that `fills` the surface, everything wrong on it. The rest is told in the build's notes. `uploaded`: the part
    came as triangles, so what is open in the user's own file is a fact they and Opus know from the start, and no stop.
    `refused`: why the case could not be made, where it could not."""
    files, wall, seed = handed
    s = from_files(files)
    # (the finest cells this build asks for on the wall: its plan's, or a size set at a place)
    asked = [float(c["size_mm"]) for c in controls if c.get("op") in ("size", FS.OP) and c.get("size_mm")]
    cell = min([cell_mm, *asked]) if cell_mm else None
    got = measure(s, None if seed is None else np.asarray(seed, float), wall, cell)
    pts = [r.pop("points") for r in got["faults"]]
    for r in got["as_drawn"]:
        r.pop("points", None)
    tmp = Path(out) / (FILE + ".part")
    tmp.write_text(json.dumps({**got, "cell_mm": cell}), encoding="utf-8")
    tmp.replace(Path(out) / FILE)
    so = [c for c in FS.of(controls) if c.get("how") == FS.SURFACE_AS_IS]
    scene_npz = Path(scene_dir) / "scene.npz"
    applied += [{"id": c.get("id"), "op": FS.OP, "how": FS.SURFACE_AS_IS, "done": True, "note": "the surface meshed as it is: "
                 + (words(got["faults"]) or "nothing is wrong on it")} for c in so]
    if got["as_drawn"]:
        notes.append(f"the surface as it is drawn: {words(got['as_drawn'])}; each body is closed by itself")
    # (sheets Opus had set apart where they touch: the mesher does that itself, on the surface it is handed)
    parted = any(c.get("how") == "part_sheets" for c in FS.of(controls))
    stops = [bool(r.get("goes_through")) or (fills and not (parted and r["what"] == STANDS)) for r in got["faults"]]
    rows, small = ([r for r, x in zip(got["faults"], stops, strict=True) if x is y] for y in (True, False))
    if small:
        notes.append(f"{SAID}{words(small)}; meshed with it"
                     + (f": no cell of {cell:.4g} mm goes through a hole of these" if any("goes_through" in r for r in small) else ""))
    if not rows:
        return ""
    said, whose = SAID + words(rows), "by Opus's choice" if so else ""
    if uploaded and not so:
        with np.load(scene_npz) as z:
            theirs = places(SF.skin_of({"part": z["X"][z["T"]] * 1e-3}))[0]
        whose = "the uploaded file has the same" if same_in(rows, theirs) else ""
    if whose:
        notes.append(f"{said}; meshed as it is: {whose}")
        return ""
    faces: list[int] = []
    pts = [p for p, x in zip(pts, stops, strict=True) if x]
    with np.load(scene_npz) as z:
        eye, face_of = _Eye(z["X"][z["T"]]), z["F"]
    for r, p in zip(rows, pts, strict=True):       # (the CAD faces its own points lie on, the most of them first)
        near = [int(face_of[eye.nearest(q)]) for q in p[np.linspace(0, len(p) - 1, min(len(p), _LOOKS)).astype(int)]]
        on = [f for f, _n in Counter(near).most_common()]
        r["cad_faces"] = [f"F{f}" for f in on]
        faces += [f for f in on if f not in faces]
    ids = [f"F{f}" for f in faces]
    scene = json.loads((Path(scene_dir) / "scene.json").read_text(encoding="utf-8"))
    by = {str(f.get("id")): f for f in scene.get("faces") or []}
    every = np.concatenate(pts)
    edge = FS.edge_there([r["at_mm"] for r in rows], scene_npz) if not cell_mm else None
    FX.write(out, {
        "why": said + ". No mesher was started" + (f": {refused}" if refused else ""), "kind": KIND, "count": len(rows), "faces": ids,
        "parts": sorted({str(p) for i in ids for p in (by.get(i) or {}).get("parts") or []}),
        "at_mm": [r["at_mm"] for r in rows], "places": rows, "they_touch_in_the_cad": False, "surface_kept": False, "stages_kept": [],
        **({"wall_cell_asked_mm": float(f"{cell_mm:.4g}")} if cell_mm else {}),
        **({"triangles_there_mm": float(f"{edge:.4g}")} if edge else {}),
        "all_mm": [[round(float(v), 5) for v in p] for p in every]})
    return said
