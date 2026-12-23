# Responsibility: ONE WAY TO FIX A SPOT ON EVERY MESHER THAT READS TRIANGLES (Snappy, cfMesh, Netgen, VMTK; Areen, 22 Dec): a build
#   that fails, or comes out with invalid cells, stops with the place - found on the surface the mesher was given when the
#   mesher names none - and Opus changes the triangles there with its own script, or asks for other cells there.
# Owns: that surface as nodes and triangles (Skin), what on it stops a mesher and where (faults), Opus's script on it in
#   the locked box with the checks after (scripts), the fixers of the meshers that keep no stage (CFMESH, NETGEN, VMTK), their stop.
# Boundaries: it decides no fix. THESE MESHERS KEEP NO STAGE: the change is only at the spot, the mesh is made again with it.
# Collaborates with: engineer/routes/foam_cfd.py and passage_cfd.py (the builds), engineer/foam_spot.py (the record, the
#   places; Snappy's own fixes), sandbox/picture_jail.run_surface (the box), cad/crossings.py.
from __future__ import annotations

import io
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import foam_spot as FS

OP, FILE = FS.OP, FS.FILE
#: triangles on one edge that fold back onto each other: their normals point apart to within this angle (degrees)
FOLD_DEG = 1.0
#: outside the spot the surface must be where it was, to this share of its size
SAME = 1e-6


@dataclass(frozen=True)
class Skin:
    """The surface a mesher reads: nodes (mm), triangles, and the patch of each triangle."""
    P: np.ndarray
    T: np.ndarray
    L: np.ndarray
    names: tuple[str, ...]

    @property
    def diag(self) -> float:
        return float(np.linalg.norm(self.P.max(axis=0) - self.P.min(axis=0))) or 1.0


def read(path: Path) -> Skin:
    """An STL (metres; its solids are the patches) or VMTK's open wall (.vtp, metres)."""
    path = Path(path)
    if path.suffix == ".vtp":
        import pyvista as pv
        m = pv.read(str(path)).triangulate()
        return Skin(np.asarray(m.points, float) * 1e3, np.asarray(m.faces).reshape(-1, 4)[:, 1:].astype(np.int64),
                    np.zeros(m.n_cells, dtype=np.int64), ("wall",))
    from meshpipeline.cad.stl_io import read_stl_solids
    got = {k: np.asarray(v, float).reshape(-1, 3, 3) for k, v in read_stl_solids(path).items() if len(v)}
    # (one 32-bit number for a corner in every solid: a rim the wall and a lid share is one row of nodes)
    X = np.concatenate(list(got.values())).reshape(-1, 3).astype(np.float32)
    _u, first, idx = np.unique(X, axis=0, return_index=True, return_inverse=True)
    P = np.concatenate(list(got.values())).reshape(-1, 3)[first] * 1e3
    T = idx.reshape(-1, 3)
    L = np.repeat(np.arange(len(got)), [len(v) for v in got.values()])
    whole = (T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])
    return Skin(P, T[whole], L[whole], tuple(got))


def write(path: Path, s: Skin) -> None:
    path = Path(path)
    if path.suffix == ".vtp":
        import pyvista as pv
        from scipy.spatial import cKDTree
        was = pv.read(str(path))
        now = pv.PolyData(s.P * 1e-3, np.column_stack([np.full(len(s.T), 3), s.T]).ravel())
        near = cKDTree(np.asarray(was.points)).query(s.P * 1e-3)[1]
        for k in was.point_data:                # (the local radius at every node: a new node takes its neighbour's)
            now.point_data[k] = np.asarray(was.point_data[k])[near]
        now.clean().save(str(path))
        return
    from meshpipeline.cad.stl_io import is_ascii_stl, write_stl_binary, write_stl_solids
    C = s.P[s.T] * 1e-3
    if is_ascii_stl(path):
        write_stl_solids(path, {n: [tuple(map(tuple, t)) for t in C[s.L == i]] for i, n in enumerate(s.names)})
    else:
        write_stl_binary(path, C)


# ------------------------------------------------------------------------------------------------- what stops a mesher
def _edges(T: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(each edge, how many triangles it has, the edge of every triangle side)."""
    e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    u, inv, n = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    return u, n, inv.ravel()


def volume(s: Skin) -> float:
    """The space the triangles enclose, mm3; under nothing when they face into it (a surface inside out)."""
    C = s.P[s.T] - s.P[0]
    return float(np.einsum("ij,ij->i", C[:, 0], np.cross(C[:, 1], C[:, 2])).sum()) / 6


def inside_out(s: Skin) -> bool:
    """Whether a closed surface faces the space it encloses: a mesher that fills it finds nothing inside."""
    return bool((_edges(s.T)[1] == 2).all()) and volume(s) < 0


def _beside(T: np.ndarray, n: np.ndarray, inv: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The edges two triangles share: (each edge, its two triangles, whether those two face opposite sides)."""
    two = np.flatnonzero(n == 2)
    order = np.argsort(inv, kind="stable")
    start = np.concatenate([[0], np.cumsum(n)])
    i, j = order[start[two]], order[start[two] + 1]
    # (each of the two runs along the edge the other way, when both face the same side)
    way = np.concatenate([T[:, 0] < T[:, 1], T[:, 1] < T[:, 2], T[:, 2] < T[:, 0]])
    return two, i % len(T), j % len(T), way[i] == way[j]


def facing_out(s: Skin) -> tuple[Skin, int]:
    """A closed surface with every triangle facing out of the space it encloses, and how many were turned. Which side is
    out is no choice of anybody's: each sheet's triangles face one way, the outermost sheet out, one inside it into its
    own hole, and so on inwards. One that is not closed comes back as it is."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import breadth_first_order, connected_components
    _u, n, inv = _edges(s.T)
    if not len(n) or not (n == 2).all():
        return s, 0
    _two, a, b, other = _beside(s.T, n, inv)
    m = len(s.T)
    link = coo_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, a])), shape=(m, m)).tocsr()
    count, sheet = connected_components(link, directed=False)
    odd = {(int(x), int(y)) for x, y in zip(np.r_[a[other], b[other]], np.r_[b[other], a[other]], strict=True)}
    turn = np.zeros(m, dtype=bool)
    of = np.split(np.argsort(sheet, kind="stable"), np.cumsum(np.bincount(sheet, minlength=count))[:-1])
    if odd:
        for mine in of:
            order, up = breadth_first_order(link, int(mine[0]), directed=False)
            for t in order[1:].tolist():
                turn[t] = turn[up[t]] ^ ((int(up[t]), t) in odd)
    T = np.where(turn[:, None], s.T[:, ::-1], s.T)
    C = s.P[T]
    vol = np.bincount(sheet, np.einsum("ij,ij->i", C[:, 0] - s.P[0], np.cross(C[:, 1] - s.P[0], C[:, 2] - s.P[0])), count)
    lo, hi = (np.array([f(C[mine], axis=(0, 1)) for mine in of]) for f in (np.min, np.max))
    for k, mine in enumerate(of):
        # (how many of the other sheets this one lies inside, by the angle each fills seen from a point of it: only one
        # whose box holds the point can)
        q, deep = C[mine[0]].mean(axis=0), 0
        for o in np.flatnonzero(((lo < q) & (q < hi)).all(axis=1)):
            if o != k:
                A = C[of[o]] - q
                r = np.linalg.norm(A, axis=2)
                over = np.einsum("ij,ij->i", A[:, 0], np.cross(A[:, 1], A[:, 2]))
                under = r.prod(axis=1) + sum((A[:, x] * A[:, y]).sum(axis=1) * r[:, z]
                                             for x, y, z in ((0, 1, 2), (1, 2, 0), (2, 0, 1)))
                deep += abs(float(np.arctan2(over, under).sum())) > np.pi       # (2 pi inside, 0 outside)
        if (vol[k] < 0) != bool(deep % 2):
            turn[mine] ^= True
    return (replace(s, T=np.where(turn[:, None], s.T[:, ::-1], s.T)), int(turn.sum())) if turn.any() else (s, 0)


def faults(s: Skin, *, rims: bool = False) -> list[dict[str, Any]]:
    """What on this surface stops a mesher, each kind with its count and places (mm). `rims`: open rims are its openings."""
    from meshpipeline.cad.crossings import find_crossings
    out = []

    def add(what: str, at: np.ndarray, n: int | None = None) -> None:
        if len(at):
            out.append({"what": what, "count": int(len(at) if n is None else n), "at": np.asarray(at, float)})
    u, n, inv = _edges(s.T)
    mid = s.P[u].mean(axis=1)
    if not rims:
        add("open edges (a hole or a gap: one triangle only)", mid[n == 1])
    add("edges with more than two triangles (a sheet or a body standing on another)", mid[n > 2])
    got = find_crossings(s.P, s.T, tolerance=1e-7 * s.diag)
    add("pairs of triangles that pass through each other",
        s.P[s.T[got.pairs]].mean(axis=(1, 2)) if got.count else np.zeros((0, 3)), got.count)
    N = np.cross(s.P[s.T[:, 1]] - s.P[s.T[:, 0]], s.P[s.T[:, 2]] - s.P[s.T[:, 0]])
    N /= np.maximum(np.linalg.norm(N, axis=1), 1e-300)[:, None]
    two, a, b, turned = _beside(s.T, n, inv)
    fold = (N[a] * N[b]).sum(axis=1) * np.where(turned, -1.0, 1.0) < -np.cos(np.radians(FOLD_DEG))
    add("folds (two neighbours lying on each other, face to face)", mid[two[fold]])
    add("neighbours that face opposite sides", mid[two[turned]])
    return out


def fault_words(rows: list[dict[str, Any]]) -> str:
    return "; ".join(f"{r['count']} {r['what']}" for r in rows)


# ------------------------------------------------------------------------------------------------- Opus's script
def _far(p: np.ndarray, s: Skin) -> np.ndarray:
    """How far each place is from the surface."""
    C = s.P[s.T]
    lo, hi, out = C.min(axis=1), C.max(axis=1), np.empty(len(p))
    for i, q in enumerate(p):
        d = np.linalg.norm(np.maximum(0, np.maximum(lo - q, q - hi)), axis=1)      # (to each one's box: never more)
        best, order = np.inf, np.argsort(d)
        for k in range(0, len(order), 256):
            if d[order[k]] >= best:
                break
            t = order[k:k + 256]
            best = min(best, float(FS._to_triangles(q, C[t, 0], C[t, 1], C[t, 2]).min()))
        out[i] = best
    return out


def _only(a: Skin, b: Skin, unit: float) -> np.ndarray:
    """a's triangles that b does not have (same corners to within `unit`, same patch)."""
    def rows(s: Skin) -> np.ndarray:
        C = np.round(s.P[s.T] / unit).astype(np.int64)
        k = np.lexsort((C[:, :, 2], C[:, :, 1], C[:, :, 0]), axis=1)
        C = np.take_along_axis(C, k[:, :, None], axis=1).reshape(len(C), 9)
        return np.ascontiguousarray(np.column_stack([C, s.L])).view(np.dtype((np.void, 80))).ravel()
    return np.flatnonzero(~np.isin(rows(a), rows(b)))


def check(was: Skin, now: Skin, at: np.ndarray, reach: float) -> tuple[str, str]:
    """(why the script's surface is not taken, '' when it is; what it changed, in words)."""
    if not len(now.T) or now.T.min() < 0 or now.T.max() >= len(now.P) or not np.isfinite(now.P).all():
        return "NODES and TRIANGLES do not make a surface", ""
    if len(now.L) != len(now.T) or set(np.unique(now.L)) != set(np.unique(was.L)):
        return ("PATCH: one number per triangle, and every patch still there ("
                + ", ".join(f"{i} {n}" for i, n in enumerate(was.names)) + ")"), ""
    unit = was.diag * 1e-9
    new, gone = _only(now, was, unit), _only(was, now, unit)
    if not len(new) and not len(gone):
        return "the script changed no triangle", ""

    def moved(some: np.ndarray, of: Skin, other: Skin) -> tuple[np.ndarray, np.ndarray]:
        """Places on these triangles, and how far each is from the other surface."""
        C = of.P[of.T[some]]
        p = np.unique(np.concatenate([C.reshape(-1, 3), C.mean(axis=1), (C + np.roll(C, 1, axis=1)).reshape(-1, 3) / 2]),
                      axis=0)
        return p, _far(p, other)
    far = 0.0
    for some, of, other in ((new, now, was), (gone, was, now)):
        if len(some):
            p, d = moved(some, of, other)
            away = np.linalg.norm(p[:, None] - at[None], axis=2).min(axis=1) > reach
            if (bad := away & (d > SAME * was.diag)).any():
                i = int(np.flatnonzero(bad)[d[bad].argmax()])
                return (f"the surface moved outside the spot too: {d[i]:.3g} mm at "
                        f"({', '.join(f'{v:.4g}' for v in p[i])}); it may change only within {reach:.3g} mm of the "
                        "places in SPOT['at_mm'] (reach_mm sets that)"), ""
            far = max(far, float(d.max()))
    for word, pick in (("open edges", lambda n: n == 1), ("edges with more than two triangles", lambda n: n > 2)):
        (u0, n0, _), (u1, n1, _) = _edges(was.T), _edges(now.T)
        if pick(n1).sum() > pick(n0).sum():
            mid = now.P[u1[pick(n1)]].mean(axis=1)
            old = was.P[u0[pick(n0)]].mean(axis=1) if pick(n0).any() else np.full((1, 3), np.inf)
            i = int(np.linalg.norm(mid[:, None] - old[None], axis=2).min(axis=1).argmax()) if len(mid) * len(old) < 4e6 else 0
            return (f"it left {int(pick(n1).sum())} {word}, there were {int(pick(n0).sum())}; one is at "
                    f"({', '.join(f'{v:.4g}' for v in mid[i])}) mm"), ""
    v0, v1 = volume(was), volume(now)
    return "", (f"{len(gone)} triangles of the mesher's surface replaced by {len(new)}, moved {far if far > unit else 0:.3g} mm at most"
                + (f", the volume inside changed by {100 * (v1 / v0 - 1):+.3g} %" if v0 else ""))



def edge_at(s: Skin, at: np.ndarray) -> float:
    """The surface's own triangles at these places: the middle of the shortest edges there, mm."""
    P = s.P[s.T]
    short = np.linalg.norm(P - np.roll(P, -1, axis=1), axis=2).min(axis=1)
    from scipy.spatial import cKDTree
    return float(np.median(short[cKDTree(P.mean(axis=1)).query(at)[1]]))


def places_of(c: dict[str, Any], run_dir: Path) -> tuple[dict[str, Any], np.ndarray, float]:
    """(the stop a fix goes on from, its places in mm, how far round each one may change)."""
    spot = FS.read(Path(run_dir) / "builds" / str(c.get("base") or "")) or {}
    at = c.get("at_mm") or spot.get("all_mm") or spot.get("at_mm") or []
    cell = FS.cell_there(spot) or 0.0
    reach = float(c.get("reach_mm") or FS.REACH_CELLS * cell)
    return spot, np.asarray(at, float).reshape(-1, 3)[:, :3], reach


def room(s: Skin, at: np.ndarray, reach: float) -> str:
    """What a script finds inside its reach, in words: large triangles leave it no node that may move."""
    from scipy.spatial import cKDTree
    near = cKDTree(np.asarray(at, float)).query(s.P)[0] <= reach
    whole = near[s.T].all(axis=1)
    held = np.zeros(len(s.P), bool)
    held[np.unique(s.T[~whole])] = True
    used = np.zeros(len(s.P), bool)
    used[np.unique(s.T)] = True
    free = int((near & used & ~held).sum())
    return (f"within {reach:.4g} mm of the places lie {int(whole.sum()):,} whole triangles and {free:,} nodes that no triangle "
            "outside shares" + ("" if free else ": there is no node to move there, so cut the triangles smaller first or give a "
                                "larger reach_mm"))


def scripts(run_dir: Path, path: Path, fixes: list[dict[str, Any]], applied: list[dict[str, Any]], *,
            cores: int = 1, cad: str | Path = "", to_mm: float = 1.0) -> None:
    """Every script of Opus's on the surface this build's mesher will read, in order, each only at its spot. Raises with
    why when one is not taken: the surface is then as it was. `cad`: the part's own file, beside the triangles (a face the
    triangles lack can only be made from it)."""
    from meshpipeline.sandbox import picture_jail as JAIL
    todo = [c for c in fixes if c.get("how") == "script"]
    s = read(path) if todo else None
    for c in todo:
        assert s is not None
        spot, at, reach = places_of(c, run_dir)
        # (a stop that named no place: the script may change the surface anywhere; what it did is measured and said)
        if not len(at):
            at, reach = s.P.mean(axis=0, keepdims=True), 2.0 * s.diag
        reach = reach or FS.REACH_CELLS * edge_at(s, at)
        buf = io.BytesIO()
        np.savez(buf, P=s.P, T=s.T, L=s.L, names=np.array(s.names))
        told = {k: v for k, v in spot.items() if k != "all_mm"} | {"at_mm": at.tolist(), "reach_mm": reach,
                                                                          "part_to_mm": to_mm}
        keep = Path(path).with_name("spot_script.npz")
        ran = JAIL.run_surface(str(c.get("code") or ""), buf.getvalue(), json.dumps(told), keep, cores=cores, cad=cad)
        if not ran.ok:
            raise RuntimeError(f"the script stopped: {ran.error}" + (f"; it printed: {ran.printed[-400:]}" if ran.printed else ""))
        with np.load(keep, allow_pickle=False) as z:
            now = replace(s, P=z["P"].astype(float), T=z["T"].astype(np.int64), L=z["L"].astype(np.int64))
        keep.unlink(missing_ok=True)
        now, turned = facing_out(now) if len(now.T) and now.T.min() >= 0 and now.T.max() < len(now.P) else (now, 0)
        why, said = check(s, now, at, reach)
        if why:
            raise RuntimeError(f"the script's surface was not taken: {why}; {room(s, at, reach)}"
                               + (f"; it printed: {ran.printed[-400:]}" if ran.printed else ""))
        s = now
        applied.append({"id": c.get("id"), "op": OP, "done": True, "note": f"your script: {said}"
                        + (f"; {turned} of its triangles faced the space it encloses, so they were turned" if turned else "")})
    if s is not None:
        write(path, s)


# ------------------------------------------------------------------------------------------------- the fixers
class Fixer:
    """What fix_spot can do on one mesher that makes its mesh in one go (engineer/session, engineer/controls)."""
    OP, FILE = OP, FILE

    def __init__(self, *hows: str, only_finer: bool = False):
        self.HOWS, self.only_finer = hows, only_finer

    def problems(self, c: dict[str, Any]) -> list[str]:
        how = c.get("how")
        if how not in self.HOWS:
            return ["how: one of " + ", ".join(self.HOWS)]
        if how == "script":
            return script_problems(c)
        return FS.problems(c)

    def before(self, c: dict[str, Any], was: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
        """Why a fix would change nothing or cannot be made as given, known before a build ("" when it can), and what it reaches."""
        spot = FS.read(was) or {}
        if c.get("how") != "cells":
            return "", {}
        size, cell = float(c["size_mm"]), FS.cell_there(spot)
        try:
            a = FS.area_of(c, spot, cell or size)
        except ValueError as exc:
            return str(exc), {}
        if a.faces:
            return "faces: this mesher sizes no single face - give at_mm with a reach_mm, or where", {}
        # (the wall's cells as built in the place asked; the stop's own cell where that build left none to read there)
        built = FS.wall_there(was, FS._metres(a)) or ([cell] if cell else [])
        said = {"reaches": FA.words(a), "cells_there_now_mm": FS._span(built) if built else "unknown"}
        if self.only_finer and built and size >= max(built):
            return f"size_mm {size:g}: the cells there are {max(built):.4g} mm already and this mesher only makes them finer there", said
        return "", said

    read, own, step = staticmethod(FS.read), staticmethod(FS.own), staticmethod(FS.step)

    def ways(self, raw: dict[str, Any]) -> dict[str, Way]:
        """Everything that can be done on this mesher, by contracts/fix_spot's names, at every stop."""
        at = () if raw.get("at_mm") else ("at_mm|where",)
        return {"size": Way("at the places; the mesh is made again with it", needs=("size_mm", *at), takes=("at_mm", "reach_mm", "where"),
                            cannot="" if "cells" in self.HOWS else "this mesher sizes every cell from the passage's own radius, "
                                   "no place alone: set_size sets the whole wall's"),
                "script": FS.SCRIPT, "repair": Way()}


def script_problems(c: dict[str, Any]) -> list[str]:
    out = [] if str(c.get("code") or "").strip() else ["code: your python; it changes NODES, TRIANGLES (and PATCH)"]
    at = c.get("at_mm")
    if at is not None and not (isinstance(at, list) and at and all(isinstance(p, list) and len(p) == 3 for p in at)):
        out.append("at_mm: points [x, y, z] in mm")
    return out


CFMESH, NETGEN, VMTK = Fixer("script", "cells", only_finer=True), Fixer("script", "cells"), Fixer("script")


def cells_where(run_dir: Path, c: dict[str, Any]) -> tuple[list[dict[str, list[float]]], float]:
    """Where a fix "cells" asks for its size: a sphere round each of its places and its boxes as given (mm), and that size."""
    spot = FS.read(Path(run_dir) / "builds" / str(c.get("base") or "")) or {}
    cell = FS.cell_there(spot) or float(c["size_mm"])
    area, _said = FS._area(c, run_dir, cell)
    at = [{"sphere": [v * 1e3 for v in s]} for s in area["spheres"]] + [{"box": [v * 1e3 for v in b]} for b in area["boxes"]]
    if area["faces"] or not at:
        raise RuntimeError("where: a box, or a point with a radius_mm (this mesher sizes no single face)")
    return at, float(c["size_mm"])


# ------------------------------------------------------------------------------------------------- the stop
def on_surface(surface: Path, count: int = 0, *, rims: bool = False) -> tuple[list[list[float]], int, str]:
    """(places in mm, how many, the words) of what is wrong on the surface a mesher was given, when it named no place."""
    if not Path(surface).is_file():
        return [], count, ""
    s = read(surface)
    rows = faults(s, rims=rims)
    if not rows and inside_out(s):
        return [], count, (". The surface it was given is closed and nothing crosses, but it is inside out: every triangle "
                           "faces the space it encloses")
    if not rows:
        return [], count, (". The surface it was given was gone through and is sound (closed, nothing crosses or folds), so "
                           "no place is known: look for the narrowest gap or thinnest wall, or change the sizes")
    return (np.concatenate([x["at"] for x in rows]).tolist(), max(count, sum(x["count"] for x in rows)),
            ". The surface it was given has, at these places: " + fault_words(rows))


def at_places(surface: Path, points_mm: list[list[float]], cell_mm: float | None, *, rims: bool = False) -> str:
    """What is wrong on the surface AT the bad cells, in words ("" when nothing is): what they came from, when it is that."""
    if not points_mm or not Path(surface).is_file():
        return ""
    from scipy.spatial import cKDTree
    s = read(surface)
    at = np.asarray(points_mm, float).reshape(-1, 3)
    reach = FS.REACH_CELLS * (cell_mm or edge_at(s, at))
    near = cKDTree(at)
    rows = [{**r, "count": int(k)} for r in faults(s, rims=rims) if (k := (near.query(r["at"])[0] <= reach).sum())]
    return f". The surface it was given has, within {reach:.3g} mm of them: {fault_words(rows)}" if rows else ""


def stopped(run_dir: Path, build_id: str, r, *, makes: str, surface: Path, cell_mm: float | None, fixes: bool,
            rims: bool = False):
    """The spot a build of these meshers failed at, or left invalid cells at, beside the build (foam_spot's record) - from the mesher's
    check when it made a mesh, else from the surface it was given. `r` comes back as a failed build then."""
    out = Path(run_dir) / "builds" / build_id

    def of(name: str) -> dict[str, Any]:
        try:
            return dict(json.loads((out / name).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return {}
    name = makes.split(":")[0]
    big = dict(of("native.json").get("oversize") or {})
    q = of("case/mesh_quality.json") or dict(of("mesh_facts.json").get("quality") or {})
    fatal = [str(x) for x in q.get("fatal") or []]
    if r.ok and not fatal:
        return r
    points: list[list[float]] = []
    count = 0
    if fatal:
        points = [[float(v) * 1e3 for v in p[:3]] for p in q.get("fatal_points") or []]
        count, kind = max(len(points), len(fatal)), "cells"
        why = f"{name} made a mesh with {', '.join(fatal)}" + (f" ({len(points)} cells or faces)" if points else "")
    elif not (out / "native.json").exists():
        kind, why = "fix" if fixes else "case", r.error
    elif big:
        kind, why = "too big", FS.too_big(big)
    else:
        kind, why = "start", r.error
    if points:
        why += at_places(surface, points, cell_mm, rims=rims)
    elif kind not in ("too big", "fix"):
        points, count, more = on_surface(surface, count, rims=rims)
        why += more
    scene = json.loads((Path(run_dir) / "scene" / "scene.json").read_text(encoding="utf-8"))
    FS.say(out, why=why, kind=kind, scene=scene, scene_npz=Path(run_dir) / "scene" / "scene.npz", cell_mm=cell_mm,
           points_mm=points, count=count, made_again="this mesher keeps no stage: the fix is made at the spot and the mesh again with it")
    r.ok, r.error = False, f"stopped at one spot: {why}"
    res = of("result.json")
    tmp = out / "result.json.part"
    tmp.write_text(json.dumps({**res, "ok": False, "error": r.error}, default=str), encoding="utf-8")
    tmp.replace(out / "result.json")
    return r
