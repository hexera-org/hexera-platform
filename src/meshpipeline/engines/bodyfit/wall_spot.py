# Responsibility: THE WALL STOPS WHERE IT FAILS AND OPUS FIXES IT THERE (Areen, 22 Dec: Opus governs the whole build and
#   decides whether a part is wrapped): a wall surface that is not
#   closed, crosses or folds, has faces gmsh would not mesh, or whose step died ends the build with the places and the
#   surface made so far, instead of being wrapped by code; the next build carries out what Opus chose.
# Owns: what is recorded of the stop (SPOT, in rec["spot"]), what is kept (JOINED, KEPT), and the faces meshed again on
#   the kept surface (apply).
# Boundaries: millimetres, inside the wall stage's own gmsh child; it chooses nothing and wraps nothing. The choice is
#   the engineer's command fix_wall (engineer/routes/hexcore, engineer/session).
# Collaborates with: engines/bodyfit/bodyfit_mesh.surface (the stage), engines/bodyfit/runner.py (the stop),
#   engineer/cfd_wall.py (what Opus is told and its script), engineer/surface_cross.again (faces meshed again).
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

#: the joined body and the surface made on it, kept beside the case for the next build
JOINED, KEPT = "bodyfit_wall_joined.brep", "bodyfit_wall_kept.npz"
#: the plan's keys: Opus's face fixes in order; this build goes on from the one before
FIXES, RESUMED = "wall_fixes", "wall_resumed"
#: how long this part's whole wall took to make (s), carried to a build that only meshes some of its faces again: a fix
#: of a few faces that says nothing for as long as the whole wall took is getting nowhere (this part's own measure)
WHOLE_S = "wall_whole_seconds"
#: inside a part of which no fluid could be made: there is no wall yet
NO_FLUID = "no_fluid"
#: a stop's mark for a wall made together with the floor it stands on, in one go
IN_ONE_GO = "made_in_one_go"
#: the wrap's own reason for each kind (wrapped_run.reason_of, alpha_wrap/words.why_wrapped)
REASONS = {"faces": "faces", "crossing": "crossing", "folded": "folded", "open_edges": "not_closed",
           "died": "wall_died", "slow": "wall_slow", "join": "join", "touching": "folded",
           "not_closed": "not_closed", "triangles": "stl", "no_fluid": "not_closed"}
#: gmsh's 2D meshers a face can be given
MESHERS = {"meshadapt": 1, "delaunay": 5, "frontal": 6}
#: a face of the wall is the picked one when this share of its own points lie on the picked place...
ON_SHARE = 0.6
#: ...within this share of the part
SAME = 1e-4
#: ...or this share of the picked place itself, whichever is larger (a curved face's flat triangles stand off it)
SAG = 2e-3
#: ...closely: this share of that
CLOSE = 0.2
#: ...facing the same way there (the cosine between the two normals)
FACING = 0.8


def chosen(spec: Mapping) -> bool:
    """Whether Opus chose to wrap this part."""
    return bool((spec.get("wrap") or {}).get("chosen"))


# ------------------------------------------------------------------------------------------------- where
def open_places(V: np.ndarray, F: np.ndarray) -> tuple[list[dict[str, Any]], int]:
    """(the holes and open rims of a triangle surface, longest first: middle, length and edges; how many there are)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    F = np.asarray(F, np.int64).reshape(-1, 3)
    e = np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    u, n = np.unique(e, axis=0, return_counts=True)
    u = u[n == 1]
    if not len(u):
        return [], 0
    ids, k = np.unique(u, return_inverse=True)
    k = k.reshape(-1, 2)
    _c, lab = connected_components(coo_matrix((np.ones(len(k)), (k[:, 0], k[:, 1])), shape=(len(ids),) * 2),
                                   directed=False)
    out = []
    length = np.linalg.norm(V[u[:, 0]] - V[u[:, 1]], axis=1)
    for c in range(int(lab.max()) + 1):
        on = lab[k[:, 0]] == c
        p = V[ids[lab == c]]
        out.append({"at_mm": p.mean(axis=0).round(3).tolist(), "rim_mm": round(float(length[on].sum()), 3),
                    "across_mm": round(float(np.linalg.norm(np.ptp(p, axis=0))), 3), "edges": int(on.sum()),
                    "on_mm": p[:: max(1, len(p) // 4)][:4].round(4).tolist()})
    out.sort(key=lambda r: -r["rim_mm"])
    return out, len(out)


def file_places(ws: Path) -> tuple[list[dict[str, Any]], int]:
    """The open rims of the staged file's own triangles (input.stl, metres)."""
    from meshpipeline.cad.alpha_wrap.mesh_ops import read_stl, weld
    try:
        T = read_stl(Path(ws) / "input.stl") * 1000.0
        diag = float(np.linalg.norm(np.ptp(T.reshape(-1, 3), axis=0)))
        return open_places(*weld(T, tol=1e-7 * diag))
    except (OSError, ValueError):
        return [], 0


def _face_points(gmsh, s: int, n: int = 6) -> np.ndarray:
    """Points on the face itself (inside its rims)."""
    return _face_samples(gmsh, s, n)[0]


def _face_samples(gmsh, s: int, n: int = 6) -> tuple[np.ndarray, np.ndarray | None]:
    """(points on the face itself, from its parameter box; its normal at each), the middles of its rim and no normals
    for a face gmsh cannot read."""
    g = gmsh.model
    try:
        lo, hi = g.getParametrizationBounds(2, s)
        uv = np.array([(lo[0] + (hi[0] - lo[0]) * (i + 0.5) / n, lo[1] + (hi[1] - lo[1]) * (j + 0.5) / n)
                       for i in range(n) for j in range(n)])
        on = [p for p in uv if g.isInside(2, s, p.tolist(), True)]
        if on:
            flat = np.array(on).ravel().tolist()
            return np.asarray(g.getValue(2, s, flat), float).reshape(-1, 3), np.asarray(g.getNormal(s, flat),
                                                                                        float).reshape(-1, 3)
    except Exception:  # noqa: BLE001 - a face gmsh cannot read: its rim
        pass
    pts = [g.getValue(1, abs(c), [sum(b[0] for b in g.getParametrizationBounds(1, abs(c))) / 2.0])
           for _d, c in g.getBoundary([(2, s)], combined=False, oriented=False)]
    return np.asarray(pts, float).reshape(-1, 3), None

def no_wrap(ws: Path, why: str, wrap: Mapping[str, Any]) -> dict[str, Any]:
    """The stop of a part Opus chose to wrap and got no wall for: the size it was tried at, the step it stopped in and how
    far that was, the file's open rims, and where the wall crossed itself. A wrap that was ended has no place: the rims are
    counted, and not told as where it stopped."""
    places, n = file_places(ws)
    at = wrap.get("crossed_at_mm") or wrap.get("crossed_with_features") or []
    alpha = float((wrap.get("first_size") or {}).get("alpha_mm") or wrap.get("alpha_mm") or 0.0)
    doing = read(ws, "mesh_stage.json")
    out = spot("not_closed", f"the wrap chosen for it could not be made: {why}", of_points(at) + ([] if wrap.get("ended") else places), open_rims=n,
               wrap_tried_mm=round(alpha, 4) or None)
    if doing.get("words"):
        out["stopped_while"] = " ".join(str(x) for x in (doing["words"], doing.get("n"), doing.get("unit")) if x)
    return out


def open_at(gmsh) -> tuple[list[int], int]:
    """WHOSE the open edges of the wall's mesh are: (the faces that did not take the edges of their own curves, so were
    meshed only in part, most edges first; how many open edges lie on a rim of the body itself, which one face alone
    ends on)."""
    from collections import Counter
    m = gmsh.model.mesh

    def edges(s: int) -> np.ndarray:
        t = np.asarray(m.getElementsByType(2, s)[1], np.int64).reshape(-1, 3)
        return np.sort(np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    per = {int(s): edges(s) for _d, s in gmsh.model.getEntities(2)}
    u, n = np.unique(np.vstack(list(per.values())), axis=0, return_counts=True)
    once = {tuple(e) for e in u[n == 1].tolist()}
    took = {s: {tuple(e) for e in es.tolist()} & once for s, es in per.items()}
    short: Counter[int] = Counter()
    rims = 0
    for _d, c in gmsh.model.getEntities(1):
        seg = np.sort(np.asarray(m.getElementsByType(1, c)[1], np.int64).reshape(-1, 2), axis=1)
        here = [e for e in map(tuple, seg.tolist()) if e in once]
        if not here:
            continue
        faces = sorted({int(f) for f in gmsh.model.getAdjacencies(1, c)[0]})
        if len(faces) == 1:
            rims += len(here)
        for f in faces if len(faces) > 1 else []:
            short[f] += sum(e not in took[f] for e in here)
    return [f for f, k in short.most_common() if k], rims


def of_faces(gmsh, faces: list[int]) -> list[dict[str, Any]]:
    out = []
    for s in faces:
        b = gmsh.model.getBoundingBox(2, s)
        out.append({"wall_face": f"W{s}", "at_mm": [round(0.5 * (b[i] + b[i + 3]), 3) for i in range(3)],
                    "across_mm": round(float(np.linalg.norm(np.subtract(b[3:], b[:3]))), 3),
                    "on_mm": _face_points(gmsh, s)[:6].round(4).tolist()})
    return out


def of_curves(gmsh, curves: list[int]) -> list[dict[str, Any]]:
    out = []
    for c in curves:
        lo, hi = gmsh.model.getParametrizationBounds(1, c)
        p = [round(float(x), 3) for x in gmsh.model.getValue(1, c, [0.5 * (lo[0] + hi[0])])]
        out.append({"at_mm": p, "on_mm": [p]})
    return out


def of_points(pts: Any) -> list[dict[str, Any]]:
    P = np.asarray(pts, float).reshape(-1, 3)
    return [{"at_mm": p, "on_mm": [p]} for p in P.round(3).tolist()]


def suspects(log: Path) -> list[int]:
    """The face gmsh was on when the wall step died or went quiet: it meshes them one at a time, so the last its log names."""
    try:
        text = log.read_text(errors="replace")[-200_000:]
    except OSError:
        return []
    # (once gmsh closed the wall's own stage, whatever ended the step was at no face)
    return [int(x) for x in re.findall(r"Meshing surface (\d+)", text.rpartition("Done meshing 2D")[2])][-1:]


def from_record(surf: Mapping[str, Any]) -> dict[str, Any] | None:
    """A stop of the wall step that wrote no spot of its own (a body on the ground), from its record."""
    got = _from_record(surf)
    return {**got, IN_ONE_GO: True} if got else None


def _from_record(surf: Mapping[str, Any]) -> dict[str, Any] | None:
    why = str(surf.get("why") or "the wall could not be made")
    if surf.get("crossing_triangles"):
        return spot("crossing", why, of_points(surf.get("crossing_at_mm") or []))
    if surf.get("folded_edges"):
        return spot("folded", why, of_points(surf.get("folded_at_mm") or []))
    if surf.get("wrap_reason") == "faces":
        boxes = (surf.get("bare_faces") or {}).get("at_mm") or []
        return spot("faces", why, of_points([[0.5 * (b[i] + b[i + 3]) for i in range(3)] for b in boxes]))
    if surf.get("wrap_reason") == "join":
        return spot("join", why, [])
    if surf.get("brep_shared_curves"):
        return spot("touching", why, [])
    if surf.get("non_manifold_edges"):
        return spot("folded", why, of_points(surf.get("shared_at_mm") or []), edges=int(surf["non_manifold_edges"]))
    if surf.get("open_places"):
        return spot("open_edges", why, list(surf["open_places"]), open_edges=int(surf.get("open_edges") or 0))
    if surf.get("volumes_at_mm"):
        return spot("not_closed", why, of_points(surf["volumes_at_mm"]),
                    **({"volumes_mm3": surf["volumes_mm3"]} if surf.get("volumes_mm3") else {}))
    if surf.get("floor_twice_mm"):
        return spot("folded", why, of_points(surf["floor_twice_mm"]))
    return None


def spot(kind: str, why: str, places: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {"kind": kind, "why": why, "places": places, **more}


# ------------------------------------------------------------------------------------------------- what is kept
def _ents(gmsh) -> list[tuple[int, int]]:
    return [(int(d), int(t)) for d, t in gmsh.model.getEntities() if d < 3]


def _place(gmsh, d: int, t: int) -> list[float]:
    return list(gmsh.model.getValue(0, t, []) if d == 0 else gmsh.model.occ.getCenterOfMass(d, t))


def arrays(gmsh) -> dict[str, np.ndarray]:
    """The mesh of the model's points, curves and faces as plain arrays, by the entity each lies on."""
    ents, m = _ents(gmsh), gmsh.model.mesh
    place, start, ustart, tags, xyz, uv, blocks, conn, at = [], [0], [0], [], [], [], [], [], 0
    for i, (d, t) in enumerate(ents):
        place.append(_place(gmsh, d, t))
        nt, nx, nu = m.getNodes(d, t, False, d > 0)
        tags.append(np.asarray(nt, np.int64))
        xyz.append(np.asarray(nx, float))
        uv.append(np.asarray(nu, float))
        start.append(start[-1] + len(nt))
        ustart.append(ustart[-1] + len(nu))
        for kind, _e, nodes in zip(*m.getElements(d, t), strict=True):
            blocks.append((i, int(kind), at, at + len(nodes)))
            conn.append(np.asarray(nodes, np.int64))
            at += len(nodes)

    def cat(rows: list, kind: type) -> np.ndarray:
        return np.concatenate(rows) if rows else np.zeros(0, kind)
    return {"entities": np.array(ents, np.int64).reshape(-1, 2), "place": np.array(place, float).reshape(-1, 3),
            "node_start": np.array(start, np.int64), "uv_start": np.array(ustart, np.int64),
            "node_tags": cat(tags, np.int64), "xyz": cat(xyz, float), "uv": cat(uv, float),
            "blocks": np.array(blocks, np.int64).reshape(-1, 4), "conn": cat(conn, np.int64)}


def keep(gmsh, ws: Path, *, mesh: bool = True) -> bool:
    """The body as joined, and the surface made on it, beside the case. Never fails the stage."""
    try:
        gmsh.write(str(Path(ws) / JOINED))
        if mesh:
            with open(Path(ws) / KEPT, "wb") as fh:
                np.savez(fh, **arrays(gmsh))
        else:
            (Path(ws) / KEPT).unlink(missing_ok=True)       # (one of an earlier wall is not this body's)
        return mesh
    except Exception as exc:  # noqa: BLE001 - then the next build makes its wall afresh
        print(f"[surface] the wall was not kept ({type(exc).__name__}: {exc})", flush=True)
        (Path(ws) / KEPT).unlink(missing_ok=True)
        return False


def put(gmsh, z: Mapping[str, np.ndarray], dims: tuple[int, ...] = (0, 1, 2)) -> None:
    m, xyz = gmsh.model.mesh, z["xyz"].reshape(-1, 3)
    ents = [tuple(map(int, e)) for e in z["entities"]]
    for i, (d, t) in enumerate(ents):
        a, e = int(z["node_start"][i]), int(z["node_start"][i + 1])
        if d in dims and e > a:
            m.addNodes(d, t, z["node_tags"][a:e], xyz[a:e].ravel(),
                       z["uv"][int(z["uv_start"][i]):int(z["uv_start"][i + 1])])
    for i, kind, a, e in z["blocks"]:
        d, t = ents[int(i)]
        if d in dims:
            m.addElementsByType(t, int(kind), [], z["conn"][int(a):int(e)])


def load(ws: Path) -> dict[str, np.ndarray]:
    with np.load(Path(ws) / KEPT, allow_pickle=False) as f:
        return {k: f[k] for k in f.files}


def restore(gmsh, ws: Path) -> bool:
    """The kept surface on the kept body, ready for faces to be meshed again. False when the body reads otherwise now."""
    z, now = load(ws), _ents(gmsh)
    if [tuple(map(int, e)) for e in z["entities"]] != now:
        return False
    b = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(b[3:], b[:3]))) or 1.0
    if np.abs(np.array([_place(gmsh, d, t) for d, t in now]) - z["place"]).max(initial=0.0) > 1e-6 * diag:
        return False
    # (gmsh makes a curve again that it did not mesh itself: it meshes them once, then the kept nodes take their place)
    was = gmsh.option.getNumber("Mesh.Renumber")
    gmsh.option.setNumber("Mesh.Renumber", 0)
    gmsh.model.mesh.clear()
    gmsh.model.mesh.generate(1)
    for d in (2, 1, 0):
        gmsh.model.mesh.clear(gmsh.model.getEntities(d))
    put(gmsh, z)
    gmsh.option.setNumber("Mesh.Renumber", was)
    return True


# ------------------------------------------------------------------------------------------------- Opus's face fixes
def named(gmsh, fix: Mapping[str, Any]) -> list[int]:
    """The wall's faces a fix names: its own by their numbers (W23, on the body kept), the part's by their places."""
    have = {int(t) for _d, t in gmsh.model.getEntities(2)}
    own = {int(str(f)[1:]) for f in fix.get("faces") or [] if str(f).startswith("W")} & have
    return sorted(own | set(find(gmsh, fix.get("pts_mm") or [])))


def find(gmsh, places: Any) -> list[int]:
    """The wall's faces lying on the picked places: one list of points for each picked face of the scene."""
    return sorted({f for pts in places or [] for f in _find_one(gmsh, pts)})


def _find_one(gmsh, pts: Any) -> list[int]:
    """The wall's faces lying on one picked face (points over it with the normal at each, mm). A join
    may have cut a face in pieces: each piece whose own points lie there, facing the same way, is one. It may have made
    two faces one: with no piece found, the faces the place itself lies on."""
    from scipy.spatial import cKDTree
    Q = np.asarray(pts, float).reshape(-1, 6)
    if not len(Q):
        return []
    b = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(b[3:], b[:3]))) or 1.0
    # (the samples meet along their triangles' sides: counted once, or their pitch reads as nothing)
    U = np.unique(np.round(Q[:, :3] / (SAME * diag)).astype(np.int64), axis=0) * (SAME * diag)
    pitch = float(np.median(cKDTree(U).query(U, k=min(2, len(U)))[0].reshape(len(U), -1)[:, -1]))
    P, N, tree = Q[:, :3], Q[:, 3:], cKDTree(Q[:, :3])
    # the points stand on the scene's flat triangles, a little inside a curved face
    sag = max(SAG * float(np.linalg.norm(np.ptp(P, axis=0))), SAME * diag)
    near = max(1.5 * pitch, sag)
    lo, hi = P.min(axis=0) - near, P.max(axis=0) + near
    # (the faces that lie on it closely first; only with none, those a coarse picture of a curved face stands off from)
    out: dict[int, list[int]] = {0: [], 1: [], 2: []}
    for _d, s in gmsh.model.getEntities(2):
        q, n = _face_samples(gmsh, s)
        if not len(q) or ((q < lo) | (q > hi)).any(axis=1).mean() > 1.0 - ON_SHARE:
            continue
        d, k = tree.query(q, k=min(12, len(P)), distance_upper_bound=near)
        d, k = d.reshape(len(q), -1), k.reshape(len(q), -1)
        ok = np.isfinite(d)
        if n is not None:
            way = np.vstack([N, np.zeros(3)])[np.where(ok, k, len(N))]
            ok &= np.abs(np.einsum("ijk,ik->ij", way, n)) >= FACING
            off = np.abs(np.einsum("ijk,ijk->ij", way, q[:, None] - np.vstack([P, np.zeros(3)])[np.where(ok, k, len(P))]))
        else:
            off = np.where(ok, d, 0.0)
        for tier, most in enumerate((CLOSE * sag, sag, near)):
            if float((ok & (off <= most)).any(axis=1).mean()) >= ON_SHARE:
                out[tier].append(int(s))
                break
    return out[0] or out[1] or out[2] or _under(gmsh, U[:: max(1, len(U) // 40)], sag)


def _under(gmsh, P: np.ndarray, sag: float) -> list[int]:
    """The faces most of these points lie on, inside their rims."""
    g, out = gmsh.model, []
    for _d, s in g.getEntities(2):
        try:
            x, uv = g.getClosestPoint(2, s, P.ravel().tolist())
        except Exception as exc:  # noqa: BLE001 - a face gmsh cannot project on
            print(f"[surface] face {s} not looked at ({type(exc).__name__})", flush=True)
            continue
        ok = np.linalg.norm(np.asarray(x).reshape(-1, 3) - P, axis=1) <= sag
        on = [g.isInside(2, s, np.asarray(uv)[2 * i:2 * i + 2].tolist(), True) > 0 for i in np.flatnonzero(ok)]
        if sum(on) >= ON_SHARE * len(P):
            out.append(int(s))
    return out

def face_mesh(gmsh, faces: list[int], place: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """These faces' triangles as they are: how many, and their edges' shortest, middle and longest (mm). In a place: those
    whose middle is in it, or that it lies on when it is smaller than a triangle."""
    from meshpipeline.cad.nearest_triangle import into
    m = gmsh.model.mesh
    L, n = [], 0
    tags, xyz, _ = m.getNodes()
    if len(tags):
        at = np.full(int(max(tags)) + 1, -1, np.int64)
        at[np.asarray(tags, np.int64)] = np.arange(len(tags))
        X = np.asarray(xyz, float).reshape(-1, 3)
        for f in faces:
            t = at[np.asarray(m.getElementsByType(2, f)[1], np.int64)].reshape(-1, 3)
            if place:
                on = _within(X[t].mean(axis=1), place)
                t = t[on if on.any() else into(X[t], place.get("balls") or [], place.get("boxes") or [])]
            n += len(t)
            L.append(np.linalg.norm(X[t] - X[np.roll(t, 1, axis=1)], axis=2).ravel())
    e = np.concatenate(L) if L else np.zeros(0)
    return {"triangles": n, "edge_mm": [float(f"{v:.4g}") for v in (e.min(), np.median(e), e.max())] if len(e) else []}


def _within(P: np.ndarray, place: Mapping[str, Any]) -> np.ndarray:
    """Which of these points are in a place."""
    on = np.zeros(len(P), bool)
    for b in place.get("balls") or []:
        on |= np.linalg.norm(P - np.asarray(b[:3], float), axis=1) <= b[3]
    for b in place.get("boxes") or []:
        on |= ((P >= np.asarray(b[:3], float)) & (P <= np.asarray(b[3:6], float))).all(axis=1)
    return on


def face_states(gmsh) -> dict[int, tuple[int, bytes]]:
    """Each face's triangles by where their corners are: two alike are the same mesh, node for node."""
    import hashlib
    m = gmsh.model.mesh
    tags, xyz, _ = m.getNodes()
    if not len(tags):
        return {}
    at = np.full(int(max(tags)) + 1, -1, np.int64)
    at[np.asarray(tags, np.int64)] = np.arange(len(tags))
    X = np.asarray(xyz, float).reshape(-1, 3)
    out = {}
    for _d, f in gmsh.model.getEntities(2):
        c = X[at[np.asarray(m.getElementsByType(2, f)[1], np.int64)]].reshape(-1, 3, 3)
        mid = c.mean(axis=1)
        out[int(f)] = (len(c), hashlib.sha256(np.ascontiguousarray(c[np.lexsort(mid.T)]).tobytes()).digest())
    return out


def remeshed_words(gmsh, faces: list[int], size: Any, was: Mapping[str, Any], state: Mapping[int, Any], letter: str,
                   place: Mapping[str, Any] | None = None) -> str:
    """What came out of a face meshed again, measured (in the place, when the fix names one): its triangles before and after
    beside the size asked, and which other faces changed."""
    now, then = face_mesh(gmsh, faces, place), face_states(gmsh)
    moved = [f for f in then if f not in faces and then[f] != state.get(f)]
    b = was.get("edge_mm") or []
    said = _there(now, size, f" (before: {was.get('triangles') or 0:,}" + (f", middle {b[1]:g} mm)" if b else ")"))
    beside = ", ".join(f"{letter}{f}" for f in sorted(moved)[:12]) + (f" and {len(moved) - 12} more" if len(moved) > 12 else "")
    return said + (f". Beside it {beside} changed too, across the edges they share" if moved else "") \
        + f". The other {len(then) - len(moved) - len(set(faces) & set(then))} faces are as they were, node for node"


def _there(now: Mapping[str, Any], size: Any, before: str = "") -> str:
    """Faces' triangles in words, beside the size asked of them."""
    e = now["edge_mm"]
    said = f"measured: {now['triangles']:,} triangles there" + (f", edges {e[0]:g} to {e[2]:g} mm, middle {e[1]:g} mm" if e else "") \
        + (f" for the {float(size):g} mm asked" if size and e else "") + before
    if size and e and e[1] < float(size) / 1.5:
        return said + ": finer than asked, held by another size in force there"
    return said + (": coarser than asked" if size and e and e[1] > 1.5 * float(size) else "")


def after(gmsh, fixes: Any, rec: dict[str, Any]) -> None:
    """What each fix set before a wall that is made afresh came to (before, set_before), measured on that wall, on its row."""
    rows = {r.get("id"): r for k in ("fixes_before", "fixes") for r in rec.get(k) or []}
    for fix in fixes or []:
        faces = named(gmsh, fix)
        if faces and (row := rows.get(fix.get("id"))) is not None:
            row["note"] = "set before the wall was made afresh, so every face has new triangles. " + _there(face_mesh(gmsh, faces), fix.get("size_mm")) + (
                f". The whole wall was then made coarser {rec['wall_refits']} time(s) to stay under the cell limit" if rec.get("wall_refits") else "")


def apply(gmsh, fix: Mapping[str, Any], rec: dict[str, Any], *, again) -> list[int]:
    """One `remesh` of Opus's on the surface in the model: the faces it names meshed again at its size and / or by its
    mesher, every other face kept triangle for triangle (`again`: surface_cross.again). The faces done; [] when none
    of them is on the wall. The record's `fixes` says each."""
    g = gmsh.model
    faces = named(gmsh, fix)
    row = {"id": fix.get("id"), "faces": fix.get("faces"), "done": bool(faces)}
    rec.setdefault("fixes", []).append(row)
    if not faces:
        row["note"] = "none of those faces was found on the wall"
        return []
    curves = curves_of(gmsh, faces)
    said, was, state = [], face_mesh(gmsh, faces), face_states(gmsh)
    if fix.get("size_mm"):
        size = float(fix["size_mm"])
        from meshpipeline.engines.bodyfit import mark_sizing as MKS
        MKS.refix(gmsh, MKS.ACTIVE[0], fix, faces)          # (over a size asked on them before, held by name)
        size_on(gmsh, faces, size, float(fix["growth"]), int(fix["base_field"]) if fix.get("base_field") else None)
        said.append(f"at {size:g} mm")
    if fix.get("mesher"):
        for f in faces:
            g.mesh.setAlgorithm(2, f, MESHERS[str(fix["mesher"])])
        said.append(f"by {fix['mesher']}")
    bare = {int(t) for _d, t in g.getEntities(2) if not len(g.mesh.getElementsByType(2, t)[0])}
    # its own curves are cut again only for a size, and then the faces across them follow; by a mesher alone the
    # edges stay as they are
    redo = set(faces) | bare
    cut = curves if fix.get("size_mm") else []
    redo |= {int(f) for c in cut for f in g.getAdjacencies(1, c)[0]}
    again(gmsh, [(2, f) for f in sorted(redo)] + [(1, c) for c in cut])
    row["note"] = f"meshed again {' '.join(said)}. " + remeshed_words(gmsh, faces, fix.get("size_mm"), was, state, "W")
    return faces


def before(gmsh, fixes: Any, rec: dict[str, Any], *, growth: float) -> list[int]:
    """Opus's `remesh` fixes set before a wall that is made afresh (nothing was kept: its step died): the faces' own
    mesher now, their size as fields to add to the wall's. The fields' numbers."""
    out, rows = [], []
    for fix in fixes:
        faces = named(gmsh, fix)
        rows.append({"id": fix.get("id"), "faces": fix.get("faces"), "found": len(faces)})
        for f in faces if fix.get("mesher") else []:
            gmsh.model.mesh.setAlgorithm(2, f, MESHERS[str(fix["mesher"])])
        if faces and fix.get("size_mm"):
            out.append(_near(gmsh, faces, float(fix["size_mm"]), growth))
    if rows:
        rec["fixes_before"] = rows
    return out


def curves_of(gmsh, faces: list[int]) -> list[int]:
    return sorted({abs(int(c)) for f in faces for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)})


def size_on(gmsh, faces: list[int], size: float, growth: float, base: int | None = None, place: Mapping[str, Any] | None = None) -> int:
    """THE SIZE OF A FIX, set as gmsh's background: `size` on these faces, or inside a place (balls [x, y, z, radius] and
    boxes, mm; only on `faces` when some are named), growing away from it by `growth` a millimetre, and `base` - the size
    field in force - everywhere else. On named faces it holds whether it is finer or coarser than theirs now; in a place it
    only makes finer, and the size round it stays where that is the finer one. Returns the field."""
    g, field = gmsh.model, gmsh.model.mesh.field
    parts = []
    if place:
        x = g.getBoundingBox(-1, -1)
        far = float(np.linalg.norm(np.subtract(x[3:], x[:3]))) or 1.0       # (past it nothing of the part is left)
        at = [("Ball", {"XCenter": b[0], "YCenter": b[1], "ZCenter": b[2], "Radius": b[3]}) for b in place.get("balls") or []] \
            + [("Box", dict(zip(("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"), b, strict=True))) for b in place.get("boxes") or []]
        for kind, says in at:
            k = field.add(kind)
            for name, v in {**says, "VIn": size, "VOut": size + growth * far, "Thickness": far}.items():
                field.setNumber(k, name, float(v))
            parts.append(_only(gmsh, k, faces, curves_of(gmsh, faces)) if faces else k)
        parts += [base] if base is not None else []
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(size, gmsh.option.getNumber("Mesh.MeshSizeMin")))
    else:
        parts.append(_near(gmsh, faces, size, growth))
        mine, on = curves_of(gmsh, faces), set(faces)
        here = field.add("Constant")
        field.setNumbers(here, "SurfacesList", faces)
        field.setNumbers(here, "CurvesList", mine)
        field.setNumber(here, "VIn", size)
        field.setNumber(here, "VOut", 1e22)
        parts.append(here)
        if base is not None:
            parts.append(_only(gmsh, base, [t for _d, t in g.getEntities(2) if t not in on],
                               [t for _d, t in g.getEntities(1) if t not in set(mine)], [t for _d, t in g.getEntities(3)]))
    low = field.add("Min")
    field.setNumbers(low, "FieldsList", parts)
    field.setAsBackgroundMesh(low)
    return int(low)


def _only(gmsh, of: int, faces: list[int], curves: list[int], volumes: list[int] | None = None) -> int:
    """A size field in force on these faces, curves and volumes alone."""
    field = gmsh.model.mesh.field
    k = field.add("Restrict")
    field.setNumber(k, "InField", of)
    field.setNumber(k, "IncludeBoundary", 0)
    for name, tags in (("SurfacesList", faces), ("CurvesList", curves), ("VolumesList", volumes or [])):
        field.setNumbers(k, name, tags)
    return int(k)


def in_place(gmsh, place: Mapping[str, Any], among: list[int] | None = None) -> tuple[list[int], list[int]]:
    """The faces (of `among`, when some are named) that reach into a place and their edges that do, by their own mesh; a
    face with none yet by its edges and by the point of it nearest the place."""
    from meshpipeline.cad.nearest_triangle import into
    g, m = gmsh.model, gmsh.model.mesh
    balls, boxes = list(place.get("balls") or []), list(place.get("boxes") or [])
    tags, xyz, _ = m.getNodes()
    at = np.zeros(int(max(tags, default=0)) + 1, np.int64)
    at[np.asarray(tags, np.int64)] = np.arange(len(tags))
    X = np.asarray(xyz, float).reshape(-1, 3)

    def meshed(d: int, t: int) -> bool:
        kinds, _els, nodes = m.getElements(d, t)
        for kind, on in zip(kinds, nodes, strict=True):
            corners = m.getElementProperties(int(kind))[5]
            n = at[np.asarray(on, np.int64)].reshape(-1, m.getElementProperties(int(kind))[3])
            for tri in [[0, 1, 1]] if d == 1 else [[0, k, k + 1] for k in range(1, corners - 1)]:
                if into(X[n[:, tri]], balls, boxes).any():
                    return True
        return False

    def nearest(t: int) -> bool:
        for c, inside in [*((b[:3], lambda p, b=b: np.linalg.norm(np.subtract(p, b[:3])) <= b[3]) for b in balls),
                          *(([(b[i] + b[i + 3]) / 2 for i in range(3)],
                             lambda p, b=b: all(b[i] <= p[i] <= b[i + 3] for i in range(3))) for b in boxes)]:
            p, uv = g.getClosestPoint(2, t, [float(v) for v in c])
            if inside(p[:3]) and g.isInside(2, t, list(uv), True):
                return True
        return False
    faces = sorted(among or [t for _d, t in g.getEntities(2)])
    edges = {c for c in curves_of(gmsh, faces) if meshed(1, c)}
    got = [t for t in faces if meshed(2, t) or not any(len(e) for e in m.getElements(2, t)[1])
           and (edges & set(curves_of(gmsh, [t])) or nearest(t))]
    return got, sorted(edges & set(curves_of(gmsh, got)))


def _near(gmsh, faces: list[int], size: float, growth: float) -> int:
    """A size field: `size` on these faces, growing away from them by `growth` a millimetre (this wall's own). The wall's smallest cell gives way to it, as an
    asked size does everywhere."""
    field = gmsh.model.mesh.field
    gmsh.option.setNumber("Mesh.MeshSizeMin", min(size, gmsh.option.getNumber("Mesh.MeshSizeMin")))
    gmsh.option.setNumber("Mesh.MeshSizeMax", max(size, gmsh.option.getNumber("Mesh.MeshSizeMax")))
    near = field.add("Distance")
    field.setNumbers(near, "SurfacesList", faces)
    grow = field.add("MathEval")
    field.setString(grow, "F", f"{size!r} + {growth!r} * F{near}")
    return int(grow)


def set_before(gmsh, fix: Mapping[str, Any], rec: dict[str, Any], law) -> None:
    """One `remesh` of Opus's set before the wall is made (inside a part): its faces' own mesher, and its size as the
    law's upper bound on them."""
    faces = find(gmsh, fix.get("pts_mm"))
    rec.setdefault("fixes", []).append({"id": fix.get("id"), "faces": fix.get("faces"), "done": bool(faces)})
    for f in faces:
        if fix.get("mesher"):
            gmsh.model.mesh.setAlgorithm(2, f, MESHERS[str(fix["mesher"])])
    if faces and fix.get("size_mm"):
        size = float(fix["size_mm"])
        on = set(faces) | {abs(int(c)) + 10**9 for f in faces
                           for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)}
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(size, gmsh.option.getNumber("Mesh.MeshSizeMin")))

        def here(d, t, x, y, z, lc):
            was = law(d, t, x, y, z, lc)
            return min(was, size) if (t if d == 2 else t + 10**9 if d == 1 else -1) in on else was
        gmsh.model.mesh.setSizeCallback(here)


def read(folder: Path, name: str = "bodyfit_surface.json") -> dict[str, Any]:
    try:
        return json.loads((Path(folder) / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
