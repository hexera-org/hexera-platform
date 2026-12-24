# Responsibility: ONE WAY TO FIX A SPOT ON EVERY MESHER THAT READS TRIANGLES (Snappy, cfMesh, Netgen, VMTK; Areen, 22 Dec): a build
#   that fails, or comes out with invalid cells, stops with the place - found on the surface the mesher was given when the
#   mesher names none - and Opus changes the triangles there with its own script, or asks for other cells there.
# Owns: that surface as nodes and triangles (Skin), what on it stops a mesher and where (faults), Opus's script on it in
#   the locked box with the checks after (scripts), the fixers of the meshers that keep no stage (CFMESH, NETGEN, VMTK), their stop.
# Boundaries: it decides no fix. THESE MESHERS KEEP NO STAGE: the change is only at the spot, the mesh is made again with it.
# Collaborates with: engineer/routes/foam_cfd.py and passage_cfd.py (the builds), engineer/foam_spot.py (the record, the
#   places; Snappy's own fixes), sandbox/picture_jail.run_surface (the box), cad/crossings.py.
from __future__ import annotations

import functools
import io
import json
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import foam_spot as FS

OP, FILE = FS.OP, FS.FILE
#: where a build says which surface its mesher read
ROOM = "script_skin.json"
#: triangles on one edge that fold back onto each other: their normals point apart to within this angle (degrees)
FOLD_DEG = 1.0
#: what goes on from the run or the mesh as it stands, with no change at a spot
ON_THE_MESH = ("as_is", "go_on")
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
    return skin_of({k: np.asarray(v, float).reshape(-1, 3, 3) for k, v in read_stl_solids(path).items() if len(v)})


def skin_of(got: dict[str, np.ndarray]) -> Skin:
    """One surface of each patch's triangles (metres)."""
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
    a, b = np.concatenate([T[:, 0], T[:, 1], T[:, 2]]), np.concatenate([T[:, 1], T[:, 2], T[:, 0]])
    many = int(T.max(initial=0)) + 1
    u, inv, n = np.unique(np.minimum(a, b).astype(np.int64) * many + np.maximum(a, b), return_inverse=True, return_counts=True)
    return np.stack([u // many, u % many], axis=1), n, inv.ravel()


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


def _mouths(s: Skin, n: np.ndarray, inv: np.ndarray) -> np.ndarray:
    """Which edges are the rim of an opening whose surface carries the part's end face too: the bore, that end face and the
    lid meet there, three triangles, two of the wall's and the lid's one. Nothing is wrong at such an edge."""
    out = np.zeros(len(n), dtype=bool)
    three = np.flatnonzero(n == 3)
    if len(three):
        start = np.concatenate([[0], np.cumsum(n)[:-1]])
        of = np.sort(np.tile(s.L, 3)[np.argsort(inv, kind="stable")][start[three][:, None] + np.arange(3)], axis=1)
        out[three] = (of[:, 0] != of[:, 2]) & ((of[:, 0] == of[:, 1]) | (of[:, 1] == of[:, 2]))
    return out


def faults(s: Skin, *, rims: bool = False) -> list[dict[str, Any]]:
    """What on this surface stops a mesher, each kind with its count and places (mm). `rims`: open rims are its openings."""
    from meshpipeline.cad.crossings import through
    from meshpipeline.engines.bodyfit.crossings import crossing_pairs
    out: list[dict[str, Any]] = []

    def add(what: str, at: np.ndarray, n: int | None = None) -> None:
        if len(at):
            out.append({"what": what, "count": int(len(at) if n is None else n), "at": np.asarray(at, float)})
    u, n, inv = _edges(s.T)
    mid = s.P[u].mean(axis=1)
    if not rims:
        add("open edges (a hole or a gap: one triangle only)", mid[n == 1])
    add("edges with more than two triangles (a sheet or a body standing on another)", mid[(n > 2) & ~_mouths(s, n, inv)])
    # (looked for on every core, as the hex core does; one counts when it goes deeper than the file's own number precision, so
    # faces that only touch never do. Two with a corner in common are neighbours: their folds are below)
    pairs = crossing_pairs(s.P[s.T], s.T, judge=partial(through, tolerance=1e-7 * s.diag))
    if len(pairs):
        add("pairs of triangles that pass through each other", s.P[s.T[pairs]].mean(axis=(1, 2)))
        out[-1]["pairs"] = pairs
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
    from meshpipeline.cad.nearest_triangle import nearest
    return nearest(np.asarray(p, float).reshape(-1, 3), s.P[s.T])[0]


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


def room(s: Skin, at: np.ndarray, reach: float, whose: str = "") -> str:
    """What a script finds inside its reach, in words: large triangles leave it no node that may move. `whose`: which
    triangles these are, where a build has others too."""
    from scipy.spatial import cKDTree
    near = cKDTree(np.asarray(at, float)).query(s.P)[0] <= reach
    whole = near[s.T].all(axis=1)
    held = np.zeros(len(s.P), bool)
    held[np.unique(s.T[~whole])] = True
    used = np.zeros(len(s.P), bool)
    used[np.unique(s.T)] = True
    free = int((near & used & ~held).sum())
    return (f"within {reach:.4g} mm of the places lie {int(whole.sum()):,} whole triangles{whose} and {free:,} nodes that no "
            "triangle outside shares" + ("" if free else ": there is no node to move there, so cut the triangles smaller first or give a "
                                "larger reach_mm"))


def leave(folder: Path, path: Path, *, cad: str | Path = "", to_mm: float = 1.0) -> None:
    """Said beside a build which surface its mesher reads, so that a script can be tried on it there at a stop, with no build."""
    (Path(folder) / ROOM).write_text(json.dumps({"skin": os.path.relpath(path, folder), "cad": str(cad), "to_mm": to_mm}), encoding="utf-8")


def _changed(run_dir: Path, s: Skin, c: dict[str, Any], *, cores: int, cad: str | Path, to_mm: float,
             wall: Callable[[dict[str, Any]], Path | None] | None = None) -> tuple[Skin, str, Any]:
    """(the surface as this script leaves it, what it did there, its run). Raises Refused with why, the places and what it had made.
    `wall`: see scripts."""
    from meshpipeline.sandbox import picture_jail as JAIL
    spot, at, reach = places_of(c, run_dir)
    # (a stop that named no place: the script may change the surface anywhere; what it did is measured and said)
    if not len(at):
        at, reach = s.P.mean(axis=0, keepdims=True), 2.0 * s.diag
    reach = reach or FS.REACH_CELLS * edge_at(s, at)
    buf = io.BytesIO()
    np.savez(buf, P=s.P, T=s.T, L=s.L, names=np.array(s.names))
    told = {k: v for k, v in spot.items() if k != "all_mm"} | {"at_mm": at.tolist(), "reach_mm": reach, "part_to_mm": to_mm}
    made = wall({**spot, "base": c.get("base")}) if wall else None
    whose = "" if wall is None else " of the part's own surface (NODES, TRIANGLES)" + (
        ", not of the wall made from it (WALL_NODES, WALL_TRIANGLES)," if made else "")
    with tempfile.TemporaryDirectory(prefix="spot_script_") as d:
        keep = Path(d) / "skin.npz"
        ran = JAIL.run_surface(str(c.get("code") or ""), buf.getvalue(), json.dumps(told), keep, cores=cores, cad=cad, wall=made)
        if not ran.ok:
            raise ran.refused()
        with np.load(keep, allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    if "same" in z and bool(z["same"].any()):
        raise JAIL.looked(ran, "it left NODES, TRIANGLES and PATCH as they were; " + room(s, at, reach, whose))
    try:
        now = replace(s, P=z["P"].astype(float), T=z["T"].astype(np.int64), L=z["L"].astype(np.int64))
        whole = bool(len(now.T)) and now.T.min() >= 0 and now.T.max() < len(now.P)
        now, turned = facing_out(now) if whole else (now, 0)
        why, said = check(s, now, at, reach)
    except Exception as exc:  # noqa: BLE001 - a fault of ours, told as ours
        raise JAIL.Refused("\n".join(x for x in (f"{JAIL.RAN_THROUGH}; {JAIL.NOT_JUDGED}{type(exc).__name__}: {exc}", ran.print_out()) if x),
                           ours=True) from exc
    if why:
        raise JAIL.Refused("\n".join(x for x in (f"the script's surface was not taken: {why}; {room(s, at, reach, whose)}", ran.print_out()) if x),
                           np.asarray(at, float).round(4).tolist(), (now.P, now.T) if whole else None)
    return now, f"your script: {said}" + (f"; {turned} of its triangles faced the space it encloses, so they were turned" if turned else ""), ran


def scripts(run_dir: Path, path: Path, fixes: list[dict[str, Any]], applied: list[dict[str, Any]], *,
            cores: int = 1, cad: str | Path = "", to_mm: float = 1.0, wall: Callable[[dict[str, Any]], Path | None] | None = None) -> None:
    """Every script of Opus's on the surface this build's mesher will read, in order, each only at its spot. Raises with
    why when one is not taken: the surface is then as it was. `cad`: the part's own file, beside the triangles (a face the
    triangles lack can only be made from it). `wall`: where a wall is meshed from this surface, the file of the one the stop
    was at, None where none was made."""
    todo = [c for c in fixes if c.get("how") == "script"]
    s = read(path) if todo else None
    for c in todo:
        assert s is not None
        s, note, _ran = _changed(run_dir, s, c, cores=cores, cad=cad, to_mm=to_mm, wall=wall)
        applied.append({"id": c.get("id"), "op": OP, "done": True, "note": note})
    if s is not None:
        write(path, s)


def tried(folder: Path, c: dict[str, Any], *, cores: int, wall: Callable[[dict[str, Any]], Path | None] | None = None) -> dict[str, Any]:
    """THE SCRIPT RUN AT THE STOP, BEFORE ANY BUILD, on the surface the stopped build's mesher read, through the very check the
    build makes: {said, surface, at}; raises Refused."""
    rec = json.loads((Path(folder) / ROOM).read_text(encoding="utf-8"))
    now, note, ran = _changed(Path(folder).parents[1], read(Path(folder) / rec["skin"]), c, cores=cores, cad=rec["cad"], to_mm=rec["to_mm"],
                              wall=wall)
    return {"said": "\n".join(x for x in (note, ran.print_out()) if x), "surface": (now.P, now.T), "at": []}


def try_script(fix: dict[str, Any], folder: Path, wall: Callable[[dict[str, Any]], Path | None] | None = None) -> Any:
    """What runs this script at the stop kept in `folder`; None when that build got to no surface."""
    from meshpipeline.engineer.routes.gmsh_fea import machine_cpus
    try:
        rec = json.loads((Path(folder) / ROOM).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if fix.get("how") != "script" or not (Path(folder) / rec["skin"]).is_file():
        return None
    return functools.partial(tried, folder, fix, cores=machine_cpus(), wall=wall)


# ------------------------------------------------------------------------------------------------- the fixers
class Fixer:
    """What fix_spot can do on one mesher that makes its mesh in one go (engineer/session, engineer/controls)."""
    OP, FILE = OP, FILE
    sizes_faces = False

    def __init__(self, *hows: str, only_finer: bool = False):
        self.HOWS, self.only_finer = hows, only_finer

    def problems(self, c: dict[str, Any]) -> list[str]:
        how = c.get("how")
        if how in ON_THE_MESH or how == FS.SURFACE_AS_IS:
            return []
        if how not in self.HOWS:
            return ["how: one of " + ", ".join((*self.HOWS, *ON_THE_MESH))]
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
        if a.faces and not self.sizes_faces:
            return "faces: this mesher sizes no single face - give at_mm with a reach_mm, or where", {}
        # (the wall's cells as built in the place asked; the stop's own cell where that build left none to read there)
        built = FS.wall_there(was, FS._metres(a)) or ([cell] if cell else [])
        said = {"reaches": FA.words(a), "cells_there_now_mm": FS._span(built) if built else "unknown"}
        if self.only_finer and built and size >= max(built):
            return f"size_mm {size:g}: the cells there are {max(built):.4g} mm already and this mesher only makes them finer there", said
        return "", said

    read, own = staticmethod(FS.read), staticmethod(FS.own)

    @staticmethod
    def step(raw: dict[str, Any]) -> str:
        """The step that failed, as the mesher's own record names it."""
        return str(raw.get("stage") or "") or {"check": "checking the finished mesh", "cells": "the finished mesh", "count": "planning the mesh",
                                               "case": "writing the case", "unmeasured": "measuring the finished mesh"}.get(
            str(raw.get("kind")), FS.step(raw))

    try_script = staticmethod(try_script)

    def ways(self, raw: dict[str, Any]) -> dict[str, Way]:
        """Everything that can be done on this mesher, by contracts/fix_spot's names, at every stop."""
        at, kind = () if raw.get("at_mm") else ("at_mm|where",), str(raw.get("kind"))
        return {"as_is": FS.THE_SURFACE_AS_IS if kind == "surface" else
                Way("the mesh kept with what checkMesh found in it, and the user told how much and where: a solver runs on it, "
                             "less exact there", cannot="this build left no finished mesh" if not raw.get("finished_mesh_kept") else
                             "" if raw.get("mesh_is_valid") else "no solver is known to run on it: its check did not finish" if kind == "check" else
                             "checkMesh calls it invalid: no solver runs on it"),
                "go_on": Way("the check run again on the mesh that was made" if kind == "check" else
                             "nothing changed, the same run again: for one stopped from outside (killed, out of memory). One that failed "
                             "on the part itself fails the same way again",
                             cannot="" if raw.get("crashed") or kind == "check" else "no run was cut short: run again unchanged it makes this same mesh"),
                "size": Way("at the places; the mesh is made again with it", needs=("size_mm", *at), takes=("at_mm", "reach_mm", "where"),
                            cannot="" if "cells" in self.HOWS else "this mesher sizes every cell from the passage's own radius, "
                                   "no place alone: set_size sets the whole wall's"),
                "script": FS.SCRIPT, "repair": Way()}


def script_problems(c: dict[str, Any]) -> list[str]:
    out = [] if str(c.get("code") or "").strip() else ["code: your python; it changes NODES, TRIANGLES (and PATCH)"]
    at = c.get("at_mm")
    if at is not None and not (isinstance(at, list) and at and all(isinstance(p, list) and len(p) == 3 for p in at)):
        out.append("at_mm: points [x, y, z] in mm")
    return out


class NetgenFixer(Fixer):
    """Netgen's own ways besides: what its one plan takes for the whole part (engines/netgen/plan.make_plan) and what can be
    done to its wall (engines/netgen/staging.close_crevices)."""
    sizes_faces = True
    #: what a way takes in `more`
    MORE = {"stack": ("first_mm", "total_mm", "growth", "run_on"), "edge_angle": ("degrees",), "close_crevices": ("width_mm",),
            "part_sheets": ()}

    def problems(self, c: dict[str, Any]) -> list[str]:
        how = str(c.get("how"))
        if how not in self.MORE:
            return super().problems(c)
        out = [f"{k} {c[k]!r}: a number above 0" for k in (*self.MORE[how], "height") if k != "run_on" and c.get(k) is not None
               and not ((FA.number(c[k]) or 0.0) > 0 or (k in ("width_mm", "height") and FA.number(c[k]) == 0))]
        if how == "stack" and c.get("run_on") is not None and not isinstance(c["run_on"], bool):
            out.append("run_on: true or false")
        if how == "stack" and c.get("growth") is not None and not out and float(c["growth"]) < 1:
            out.append("growth: 1 or more, each layer over the one below it")
        if how == "edge_angle" and not out and not 0 < (FA.number(c.get("degrees")) or 0.0) < 180:
            out.append("degrees: above 0 and under 180")
        return out

    def ways(self, raw: dict[str, Any]) -> dict[str, Way]:
        got = super().ways(raw)
        at = () if raw.get("at_mm") else ("at_mm|where|faces",)
        return {"size": replace(got["size"], needs=("size_mm", *at), takes=("at_mm", "reach_mm", "where", "faces")),
                "layers": Way("on the whole wall, for Netgen grows one stack: its count, its height, first_mm, total_mm or growth. "
                              "Netgen cuts a stack short where it would run into another wall; run_on true lets it grow on",
                              needs=("count|height|" + "|".join(self.MORE["stack"]),), more=self.MORE["stack"]),
                "edge_angle": Way("Netgen cuts the surface into faces at every edge sharper than this many degrees, 30 by itself, and "
                                  "meshes face by face: another angle gives it other faces, over the whole part",
                                  needs=("degrees",), more=self.MORE["edge_angle"]),
                "close_crevices": Way("slits shut where they open into the passage, the rest of the wall as it is: those under "
                                      "width_mm, or under a fiftieth of the narrowest opening when it is left out",
                                      more=self.MORE["close_crevices"]),
                "part_sheets": Way("where two sheets of the wall touch, along an edge with more than two triangles or at a corner, they "
                                   "are set a few millionths of the part's size apart, so that each edge has two"),
                **{k: v for k, v in got.items() if k != "size"}}

    def own(self, a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
        how, more = str(a["how"]), dict(a.get("more") or {})
        if how == "layers":
            return {"op": OP, "how": "stack", **{k: a[k] for k in ("count", "height") if a.get(k) is not None}, **more}
        return {"op": OP, "how": how, **more} if how in self.MORE else FS.own(a, raw)


CFMESH, VMTK = Fixer("script", "cells", only_finer=True), Fixer("script")
NETGEN = NetgenFixer("script", "cells", *NetgenFixer.MORE)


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
                           "no place is known")
    return (np.concatenate([x["at"] for x in rows]).tolist(), max(count, sum(x["count"] for x in rows)),
            ". The surface it was given has, at these places: " + fault_words(rows))


def surface_facts(surface: Path, cell_mm: float | None, *, rims: bool = False) -> dict[str, Any]:
    """What the surface a mesher was given has or has not, for a stop that names no place: told as that, never as the
    place it stopped at. Every fault with its place and what it is."""
    if not Path(surface).is_file():
        return {}
    s = read(surface)
    rows = faults(s, rims=rims)
    said = fault_words(rows) if rows else (
        "closed and nothing crosses, but inside out: every triangle faces the space it encloses" if inside_out(s) else
        "sound: closed, nothing crosses or folds")
    at = [{"at_mm": p, "how_many": n, "what": r["what"]} for r in rows
          for p, n in _together(r["at"], FS.JOIN_CELLS * (cell_mm or edge_at(s, r["at"])))]
    return {"the_surface_it_was_given": said, **({"faults_of_that_surface": at} if at else {})}


def _together(at: np.ndarray, near_mm: float) -> list[tuple[list[float], int]]:
    """Points that lie together as one place: (one of them, the nearest to their middle; how many), most first."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    pairs = cKDTree(at).query_pairs(near_mm, output_type="ndarray")
    _k, of = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(at),) * 2), directed=False)
    out = []
    for g in np.unique(of):
        P = at[of == g]
        out.append(([round(float(v), 4) for v in P[np.linalg.norm(P - P.mean(axis=0), axis=1).argmin()]], len(P)))
    return sorted(out, key=lambda x: -x[1])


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


def _cells_planned(case: Path, nat: dict[str, Any]) -> int | None:
    """The cells a run was planned for: as the mesher's own record says, else the plan its size brake reads."""
    from meshpipeline.engines.size_brake import PLAN_CELLS_FILE
    if nat.get("cells_planned"):
        return int(nat["cells_planned"])
    try:
        return int(json.loads((case / PLAN_CELLS_FILE).read_text(encoding="utf-8")).get("plan_cells") or 0) or None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _cut_short(nat: dict[str, Any], name: str, planned: int | None) -> tuple[str, str, dict[str, Any]]:
    """(the kind, the words, the figures) of a run that did not end by itself: out of memory, no sign of life, killed or
    crashed. ("", "", {}) for one that did."""
    from meshpipeline.contracts.native_time import STALL_WINDOW_S
    from meshpipeline.engineer.routes.base import exit_words, last_words
    rc, last = int(nat.get("rc") or 0), last_words(str(nat.get("log_tail") or ""))
    last = f". The last of its log: {last}" if last else ""
    if nat.get("out_of_memory"):
        got = {k: nat[k] for k in ("used_gib", "limit_gib") if nat.get(k) is not None}
        room = f" ({float(got['used_gib']):.3g} GiB in use" + (f" of {float(got['limit_gib']):.3g}" if "limit_gib" in got else "") + ")" \
            if "used_gib" in got else ""
        return "memory", f"{name} was stopped before the machine ran out of memory{room}" + (
            f"; the mesh was planned for {planned:,} cells" if planned else ""), {**got, **({"cells_planned": planned} if planned else {})}
    if nat.get("stalled"):
        where = f" in {nat['stalled_stage']}" if nat.get("stalled_stage") else ""
        return "stalled", f"{name} was silent for {float(nat.get('silent_s') or STALL_WINDOW_S):.0f} s{where}, so it was stopped{last}", {}
    if rc < 0 or rc > 128:
        return "crashed", f"{name} {exit_words(rc)}{last}", {}
    return "", "", {}


def stopped(run_dir: Path, build_id: str, r, *, makes: str, surface: Path, cell_mm: float | None, fixes: bool,
            rims: bool = False, kept_so: bool = False, at_mm: list[list[float]] | None = None):
    """The spot a build of these meshers failed at, or left faults at, beside the build (foam_spot's record): what checkMesh
    found when there is a mesh, what the mesher's own record says of the step that failed when there is none (`at_mm`: the
    places it named itself). `r` comes back as a failed build then. `kept_so`: Opus chose to keep the mesh with the faults a
    solver runs on."""
    from meshpipeline.engines.check_stops import stops
    from meshpipeline.engines.count_aim import CLASH
    out = Path(run_dir) / "builds" / build_id

    def of(name: str | Path) -> dict[str, Any]:
        try:
            return dict(json.loads((out / name).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return {}
    name, nat = makes.split(":")[0], of("native.json")
    # (a mesh a step gave up half way through lies there too: it stands when its mesher said it was done)
    mesh = (out / "case" / "constant" / "polyMesh" / "owner").is_file() and int(nat.get("rc") or 0) == 0 and "rc" in nat
    found, failed, big = stops(of("case/mesh_quality.json")), dict(nat.get("stop") or {}), dict(nat.get("oversize") or {})
    if r.ok and (found is None or (kept_so and found.valid)):
        if found is not None:
            r.notes.append(f"{found.words}: kept as it is, by choice")
        return r
    kind, cut, more = _cut_short(nat, name, _cells_planned(out / "case", nat))
    points: list[list[float]] = []
    count = 0
    if found is not None:
        points, count = [[v * 1e3 for v in p] for p in found.at], found.count
        kind, why = ("check", f"{name} made a mesh, and {found.words}") if found.unmeasured else ("cells", f"{name} made a mesh; {found.words}")
        more = {**({"failed_checks": found.checks} if found.checks else {}), **({"mesh_is_valid": True} if found.valid else {}),
                **({"mesh_is_valid_but_for_skewed_faces": True} if found.valid else {})}
    elif not (out / "native.json").exists():
        kind, why = "count" if r.error.startswith(CLASH) else "fix" if fixes else "case", r.error
    elif big:
        kind, why, more = "too big", FS.too_big(big), {}
    elif failed or kind:
        points, count = [list(p)[:3] for p in failed.get("at_mm") or []], int(failed.get("count") or 0)
        # (the program that died is not always the mesher: its record names it, and then nothing here names another)
        own, planned = str(failed.get("why") or ""), more.get("cells_planned")
        why = own + (f"; the mesh was planned for {planned:,} cells" if planned else "") if own else cut or r.error
        kind, more = kind or "step", {**more, **({"crashed": True} if kind else {}), **({"stage": str(failed["step"])} if failed.get("step") else {})}
    else:
        kind, why = "unmeasured" if mesh else "start", r.error
    if at_mm and not points:
        points, count = [list(p) for p in at_mm], len(at_mm)
    if points:
        why += at_places(surface, points, cell_mm, rims=rims)
    elif kind not in ("too big", "fix", "count", "check", "memory"):
        more.update(surface_facts(surface, cell_mm, rims=rims))
    scene = Path(run_dir) / "scene" / "scene.json"
    kept: dict[str, Any] = {"finished_mesh_kept": True} if mesh else {}
    FS.say(out, why=why, kind=kind, scene=of(scene.resolve()), scene_npz=scene.with_suffix(".npz"), cell_mm=cell_mm,
           points_mm=points, count=count, **kept, **more,
           made_again="the whole mesh, with a change to the surface or its sizes in it: this mesher makes it in one go")
    # (numbers that cannot all hold are read by their first words: engineer/session)
    r.ok, r.error = False, r.error if kind == "count" else f"stopped at one spot: {why}"
    res = of("result.json")
    tmp = out / "result.json.part"
    tmp.write_text(json.dumps({**res, "ok": False, "error": r.error}, default=str), encoding="utf-8")
    tmp.replace(out / "result.json")
    return r


# ------------------------------------------------------------------------------------------------- the mesh that stands
def keeps(controls: list[dict[str, Any]]) -> bool:
    """Whether Opus chose to keep the mesh with the faults a solver runs on."""
    return any(c.get("how") == "as_is" for c in FS.of(controls))


def finished(run_dir: Path, controls: list[dict[str, Any]]) -> tuple[Path, dict[str, Any], dict[str, Any], bool] | None:
    """THE MESH A STOP LEFT IS NOT MADE AGAIN TO BE KEPT, OR TO BE CHECKED: the build of the stop, Opus's word on it, that build's
    job and whether its check is run again, when that word is the only thing new. None: this build makes its mesh."""
    c = next(iter(reversed(FS.of(controls))), {})
    base = Path(run_dir) / "builds" / str(c.get("base") or "-")
    again = c.get("how") == "go_on" and (FS.read(base) or {}).get("kind") == "check"
    if not (again or c.get("how") == "as_is") or not (base / "case" / "constant" / "polyMesh" / "owner").is_file():
        return None
    try:
        job = dict(json.loads((base / "job.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None
    if FS._plain([x for x in controls if x is not c]) != FS._plain(list(job.get("controls") or [])):
        return None
    return base, c, job, again


def on_the_mesh(route: Any, run_dir: Path, build_id: str, controls: list[dict[str, Any]],
                made: tuple[Path, dict[str, Any], dict[str, Any], bool], *, stall_s: float) -> Any:
    """The build that goes on from the finished mesh of the stop (`finished`): kept as Opus says, or checked again."""
    from meshpipeline.engineer.routes import stands as ST
    from meshpipeline.engineer.routes.base import BuildResult, write_json
    from meshpipeline.engineer.routes.hexcore import run_case
    from meshpipeline.engines.bodyfit import local_rework as LRW
    (base, c, job, again), out = made, Path(run_dir) / "builds" / build_id
    t0 = time.monotonic()
    shutil.rmtree(out / "case", ignore_errors=True)
    shutil.copytree(base / "case", out / "case", ignore=shutil.ignore_patterns(".native_payload"))
    for f in ("plan.json", "native.json"):
        if (base / f).is_file():
            shutil.copy2(base / f, out / f)
    stood, notes = ST.rows_of(base, controls)
    rows = [*stood, {"id": c.get("id"), "op": OP, "how": c["how"], "done": True, "note":
            "the check run again on the mesh that was made; nothing was made again" if again else "the mesh kept as it is, what checkMesh found with it"}]

    def ended(why: str, *, ours: bool = False) -> Any:
        write_json(out / "result.json", {"ok": False, "engine": route.name, "applied": rows, "notes": [], "error": why})
        return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1), engine=route.name, applied=rows, error=why,
                           ours=ours)
    if again:
        # (the machine that has OpenFOAM: a rework of no place checks the mesh as it stands)
        (out / "case" / "mesh_quality.json").unlink(missing_ok=True)
        write_json(out / "case" / LRW.REWORK_FILE, {"base": base.name, "reworks": []})
        try:
            ran = run_case(out / "case", job_id=route.job_id, pass_no=route._pass(run_dir))
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return ended(ST.not_run(exc), ours=True)
        if fault := ST.machine_fault(ran):
            return ended(ST.not_run(fault), ours=True)
        if not (out / "case" / "mesh_quality.json").is_file():
            return ended(f"the check did not come back: {FX.ends(ran.get('log_tail'))}")
    write_json(out / "result.json", {"ok": False, "engine": route.name, "applied": rows, "notes": notes, "error": ""})
    write_json(out / "job.json", {**job, "out": str(out), "controls": list(controls),
                                  **({"polymesh": str(out / "case" / "constant" / "polyMesh")} if job.get("polymesh") else {})})
    return ST.measured(route, out, t0, stall_s)
