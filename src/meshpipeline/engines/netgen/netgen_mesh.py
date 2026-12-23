# Responsibility: Mesh one staged fluid boundary with Netgen in the mesh image: tetrahedra with prism layers on the wall, every patch under its staged name, written as a gmsh 2.2 volume file.
# Owns: reading the staged named-solid STL, Netgen's surface and volume meshing, naming each Netgen face from the staged patch it lies on, the node order gmsh expects, and the run's report.
# Boundaries: a STANDALONE SCRIPT run by the netgen interpreter (/opt/netgen-env, NETGEN_PYTHON) as a subprocess - it imports only netgen, numpy, scipy and the standard library, never meshpipeline. It writes files into the workspace and decides nothing about the plan: netgen_spec.json says what to build.
# Collaborates with: engines/netgen/runner.py (runs it, converts its output with gmshToFoam), engines/netgen/plan.py (writes the spec it reads).
"""usage: netgen-python netgen_mesh.py <workspace>

Reads   <ws>/fluid_boundary.stl   the staged fluid boundary: one named ASCII solid per patch, metres
        <ws>/netgen_spec.json     the plan (engines/netgen/plan.py): sizes, layers, angles
        <ws>/netgen_size.txt      optional: local cell sizes at wall points (Netgen's meshsize file)
Writes  <ws>/mesh_volume.msh      gmsh 2.2 ASCII: the tetrahedra and prisms (physical "fluid") and
                                  every boundary face under the physical name of its staged patch
        <ws>/netgen_run.json      how far it came and what was built: the step, cells by type, patches, seconds, and on
                                  a failure why and where (at_m)
Exit 0 when a volume was written, 2 when Netgen produced no volume, 3 when a face could not be named.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

try:
    from netgen_sheets import inside, sheets_apart  # beside this script
except ImportError:                                  # (read as a module of the package)
    from meshpipeline.engines.netgen.netgen_sheets import inside, sheets_apart

#: gmsh 2.2 element type of each Netgen volume element, by its node count
GMSH_VOLUME = {4: 4, 5: 7, 6: 6, 8: 5}
#: the physical tag of the fluid volume (patches count from 1)
FLUID_TAG = 1000
#: a Netgen face is named by the staged patch most of its triangles lie on; a face whose share of
#: its majority patch is below this is split element by element instead
FACE_PURITY = 0.98
#: ...unless every patch those triangles name came out its staged size within this share: then the face is one patch's,
#: and it is only its elements beside a rim that lie as near to the other (a 0.05 mm fillet between a wall and a lid)
PATCH_AREA = 0.05


def read_solids(path: Path) -> dict[str, np.ndarray]:
    """Every named solid of an ASCII STL as an (n, 3, 3) array; a name written as several solids
    (a wall in two pieces) is one entry."""
    solids: dict[str, list] = {}
    name = "wall"
    cur: list[list[float]] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            s = line.strip()
            if s.startswith("endsolid"):
                if cur:
                    solids.setdefault(name, []).append(np.asarray(cur, dtype=np.float64).reshape(-1, 3, 3))
                cur = []
            elif s.startswith("solid"):
                name, cur = (s[5:].strip() or "wall"), []
            elif s.startswith("vertex"):
                cur.append([float(v) for v in s.split()[1:4]])
    return {k: np.concatenate(v) for k, v in solids.items()}


#: corners closer than this share of the boundary's diagonal are one point (a scanned vessel's STL
#: carries corners 1e-8 m apart, and Netgen's STL reader died on the slivers between them)
#: (Netgen looks for them in a box of 1e-6 each way, so up to 1.73e-6 apart: a pair between the two was left for it to
#: join, and the triangles that collapsed there ended the valve's mesh)
WELD_SHARE = 2e-6
#: a triangle lower than this share of the diagonal has its three corners on one line (Netgen's process died on ones of
#: 0.0004 mm in a 67 mm part; with those taken out the same wall meshed, 22 Dec)
FLAT_SHARE = 1e-5


def without_flat(F: np.ndarray, X: np.ndarray, labels: np.ndarray, tol: float) -> tuple[np.ndarray, np.ndarray, int]:
    """Triangles with three separate corners on one line, taken out without opening the surface. Such a triangle holds
    a corner that lies on its neighbour's edge; dropping it tears both its short edges open (a five-way valve: 7 dropped,
    21 open edges, and no mesh came of it). The neighbour across its long edge is split at that corner instead."""
    F, labels, gone = F.copy(), labels.copy(), 0
    for _ in range(8):
        T = X[F]
        E = np.stack([np.linalg.norm(T[:, (k + 1) % 3] - T[:, k], axis=1) for k in range(3)], axis=1)
        area = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
        flat = np.flatnonzero(area <= np.maximum(tol * tol, 0.5 * tol * E.max(axis=1)))
        if not len(flat):
            break
        at: dict[tuple[int, int], list[int]] = {}
        for t, f in enumerate(F.tolist()):
            for k in range(3):
                at.setdefault((min(f[k], f[(k + 1) % 3]), max(f[k], f[(k + 1) % 3])), []).append(t)
        used: set[int] = set()
        drop: list[int] = []
        add: list[list[int]] = []
        tag: list[int] = []
        is_flat = set(flat.tolist())
        for t in flat.tolist():
            k = int(np.argmax(E[t]))
            a, c, b = int(F[t][k]), int(F[t][(k + 1) % 3]), int(F[t][(k + 2) % 3])
            mates = [m for m in at[(min(a, c), max(a, c))] if m != t]
            if len(mates) != 1 or {t, mates[0]} & used:
                continue
            m = mates[0]
            d = [int(v) for v in F[m] if int(v) not in (a, c)]
            if len(d) != 1 or d[0] == b or (m in is_flat and E[m].max() > E[t].max()):
                continue
            row = [int(v) for v in F[m]]
            add += [[b if v == a else v for v in row], [b if v == c else v for v in row]]
            tag += [int(labels[m])] * 2
            drop += [t, m]
            used |= {t, m}
        if not drop:
            break
        keep = np.ones(len(F), dtype=bool)
        keep[drop] = False
        F = np.concatenate([F[keep], np.asarray(add, dtype=F.dtype)])
        labels = np.concatenate([labels[keep], np.asarray(tag, dtype=labels.dtype)])
        gone += len(drop) // 2
    return F, labels, gone


def _films(X: np.ndarray, F: np.ndarray, tol: float) -> np.ndarray:
    """The triangles that lie back to back on another with metal beyond both: a film of fluid with no thickness, which is
    no fluid. One of the two left would open the skin at its rim. (With fluid beyond both it is a sheet of metal with no
    thickness, a wall: one of the two stays.)"""
    low = np.argmin(F, axis=1)
    turned = np.take_along_axis(F, (low[:, None] + np.arange(3)) % 3, axis=1)         # (the smallest corner first)
    _k, of = np.unique(np.sort(F, axis=1), axis=0, return_inverse=True)
    of, sign = np.asarray(of).ravel(), np.where(turned[:, 1] < turned[:, 2], 1, -1)
    n = int(of.max()) + 1 if len(of) else 0
    both = (np.bincount(of, sign, n) == 0) & (np.bincount(of, minlength=n) > 1)
    real = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
    gone = []
    for t in np.flatnonzero(both[of] & real & (sign > 0)):
        a, b, c = X[F[t]]
        w = np.cross(b - a, c - a)
        if (size := float(np.linalg.norm(w))) > 0.0 and not inside(X, F, (a + b + c) / 3.0 + 3.0 * tol * w / size):
            gone.append(of[t])
    return np.flatnonzero(np.isin(of, gone))


def welded(tris: np.ndarray, labels: np.ndarray, *, part: bool = False) -> tuple[np.ndarray, np.ndarray, dict]:
    """The staged triangles with near-coincident corners merged, the ones that collapse to an edge and exact repeats
    dropped, and the flat ones taken out without opening the surface - each kept triangle keeps its label. `part`: where two
    sheets of the skin touch, they are set a hair apart (netgen_sheets)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    P = tris.reshape(-1, 3)
    diag = float(np.linalg.norm(P.max(axis=0) - P.min(axis=0))) or 1.0
    tol = WELD_SHARE * diag
    pairs = cKDTree(P).query_pairs(tol, output_type="ndarray")
    if len(pairs):
        g = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(P), len(P)))
        _n, comp = connected_components(g, directed=False)
        first = np.full(comp.max() + 1, -1, dtype=np.int64)
        order = np.arange(len(P))[::-1]
        first[comp[order]] = order
        P = P[first[comp]]
    X, idx = np.unique(P, axis=0, return_inverse=True)
    joined = len(np.unique(tris.reshape(-1, 3), axis=0)) - len(X)
    F = np.asarray(idx).reshape(-1, 3)
    keep = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
    _k, first_of = np.unique(np.sort(F, axis=1), axis=0, return_index=True)
    unique = np.zeros(len(F), dtype=bool)
    unique[first_of] = True
    unique[_films(X, F, tol)] = False
    keep &= unique
    F, labels, flat = without_flat(F[keep], X, labels[keep], FLAT_SHARE * diag)
    parted = 0
    if part:
        X, F, own, parted = sheets_apart(X, F, tol)
        labels = labels[own]
    e, uses = np.unique(np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1), axis=0,
                         return_counts=True)
    odd = e[uses != 2]
    return X[F], labels, {"merged_corners": int(len(pairs)), "joined": int(joined), "joined_within_m": tol,
                          "dropped": int((~keep).sum()), "flat": flat, "parted": parted,
                          "edges_not_of_two": len(odd), "not_of_two_at": X[odd].mean(axis=1).tolist()}


def write_plain_stl(path: Path, tris: np.ndarray, normals: np.ndarray) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("solid fluid\n")
        for t, n in zip(tris, normals):
            fh.write(f"facet normal {n[0]:.9e} {n[1]:.9e} {n[2]:.9e}\nouter loop\n")
            for v in t:
                fh.write(f"vertex {v[0]:.12e} {v[1]:.12e} {v[2]:.12e}\n")
            fh.write("endloop\nendfacet\n")
        fh.write("endsolid fluid\n")


def oriented(cells: np.ndarray, pts: np.ndarray, nverts: int) -> tuple[np.ndarray, int]:
    """Volume elements in gmsh's node order (positive volume). Netgen numbers its elements the
    other way round; each element is checked on its own, so a mixed mesh comes out right too."""
    a = np.asarray(cells, dtype=np.int64)
    if not len(a):
        return a, 0
    X = pts[a]
    if nverts == 4:
        s = np.einsum("ij,ij->i", np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), X[:, 3] - X[:, 0])
        swap = [0, 2, 1, 3]
    elif nverts == 6:
        n = np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0])
        s = np.einsum("ij,ij->i", n, X[:, 3:6].mean(1) - X[:, 0:3].mean(1))
        swap = [0, 2, 1, 3, 5, 4]
    elif nverts == 5:
        n = np.cross(X[:, 2] - X[:, 0], X[:, 3] - X[:, 1])
        s = np.einsum("ij,ij->i", n, X[:, 4] - X[:, 0:4].mean(1))
        swap = [0, 3, 2, 1, 4]
    else:
        n = np.cross(X[:, 2] - X[:, 0], X[:, 3] - X[:, 1])
        s = np.einsum("ij,ij->i", n, X[:, 4:8].mean(1) - X[:, 0:4].mean(1))
        swap = [0, 3, 2, 1, 4, 7, 6, 5]
    bad = s < 0
    a[bad] = a[bad][:, swap]
    return a, int(bad.sum())


#: the tetrahedra each element type is cut into to be measured
_AS_TETS = {4: ((0, 1, 2, 3),), 5: ((0, 1, 2, 4), (0, 2, 3, 4)), 6: ((0, 1, 2, 3), (1, 2, 3, 4), (2, 3, 4, 5)),
            8: ((0, 1, 3, 4), (1, 2, 3, 6), (1, 3, 4, 6), (1, 4, 5, 6), (3, 4, 6, 7))}
#: the least share of the fluid's volume the cells must fill: chords across curved walls cost a few percent,
#: a volume step that stopped after the wall layers leaves nearly all of it empty
MIN_FILLED = 0.9


def cells_volume(vols: dict[int, np.ndarray], pts: np.ndarray) -> float:
    total = 0.0
    for nv, a in vols.items():
        for t in _AS_TETS[nv]:
            p = [pts[a[:, i]] for i in t]
            total += float(np.abs(np.einsum("ij,ij->i", np.cross(p[1] - p[0], p[2] - p[0]), p[3] - p[0])).sum()) / 6
    return total


def enclosed_volume(tris: np.ndarray) -> float:
    return abs(float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum())) / 6


def point_triangle_distance(p: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """Distance from each point p[i] to the triangle tri[i] (Ericson's closest-point regions)."""
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = np.einsum("ij,ij->i", ab, ap), np.einsum("ij,ij->i", ac, ap)
    bp = p - b
    d3, d4 = np.einsum("ij,ij->i", ab, bp), np.einsum("ij,ij->i", ac, bp)
    cp = p - c
    d5, d6 = np.einsum("ij,ij->i", ab, cp), np.einsum("ij,ij->i", ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        denom = va + vb + vc
        v = np.where(denom != 0, vb / denom, 0.0)
        w = np.where(denom != 0, vc / denom, 0.0)
        q = a + ab * v[:, None] + ac * w[:, None]                    # inside the face
        t_ab = np.clip(np.where(d1 - d3 != 0, d1 / (d1 - d3), 0), 0, 1)
        t_ac = np.clip(np.where(d2 - d6 != 0, d2 / (d2 - d6), 0), 0, 1)
        t_bc = np.clip(np.where((d4 - d3) + (d5 - d6) != 0, (d4 - d3) / ((d4 - d3) + (d5 - d6)), 0), 0, 1)
    e_ab = a + ab * t_ab[:, None]
    e_ac = a + ac * t_ac[:, None]
    e_bc = b + (c - b) * t_bc[:, None]
    inside = (va >= 0) & (vb >= 0) & (vc >= 0)
    cands = np.stack([np.where(inside[:, None], q, e_ab), e_ab, e_ac, e_bc], axis=1)
    return np.min(np.linalg.norm(cands - p[:, None, :], axis=2), axis=1)


#: the most sample points spread over the staged triangles for naming (the spacing widens to fit)
SAMPLES_MAX = 3_000_000
#: how many of a patch's nearest sample points stand for it at an element
NAMING_CANDIDATES = 32


def sample_triangles(tris: np.ndarray, spacing: float) -> tuple[np.ndarray, np.ndarray]:
    """Points over every triangle no further apart than about `spacing` (each triangle's corners,
    centre and a barycentric grid as fine as its longest edge needs), and the triangle each point
    belongs to. The spacing widens until the count fits SAMPLES_MAX."""
    longest = np.max(np.stack([np.linalg.norm(tris[:, i] - tris[:, (i + 1) % 3], axis=1)
                               for i in range(3)]), axis=0)
    s = max(float(spacing), 1e-12)
    while True:
        n = np.clip(np.ceil(longest / s).astype(np.int64), 1, 400)
        if int(((n + 1) * (n + 2) // 2).sum()) <= SAMPLES_MAX or s > 1e6:
            break
        s *= 1.5
    pts, own = [tris.mean(axis=1)], [np.arange(len(tris))]
    for m in np.unique(n):
        sel = np.flatnonzero(n == m)
        ij = np.array([(i, j) for i in range(m + 1) for j in range(m + 1 - i)], float) / m
        w = np.column_stack([1.0 - ij.sum(axis=1), ij[:, 0], ij[:, 1]])        # (q, 3)
        p = np.einsum("qk,tkd->tqd", w, tris[sel]).reshape(-1, 3)
        pts.append(p)
        own.append(np.repeat(sel, len(w)))
    return np.concatenate(pts), np.concatenate(own)


def name_faces(mesh, tris: np.ndarray, labels: np.ndarray, names: list[str]) -> dict:
    """Give every Netgen surface face the name of the staged patch it lies on (nearest staged
    triangle of each surface element, majority per face). A face that straddles two patches - an
    opening whose rim Netgen did not keep as an edge - cannot carry one name: it is reported, and
    the run fails rather than deliver an opening of the wrong size."""
    from scipy.spatial import cKDTree
    pts = np.asarray(mesh.Coordinates(), float)
    a2 = mesh.Elements2D().NumPy()
    fi = np.asarray(a2["index"], dtype=np.int64)
    tri3 = np.asarray(a2["nodes"], dtype=np.int64).reshape(len(a2), -1)[:, :3] - 1
    cen = pts[tri3].mean(axis=1)
    # CANDIDATES FROM POINTS SPREAD OVER EVERY STAGED TRIANGLE, not from its centre: a CAD
    # tessellation's cylinder is slivers spanning the whole pipe, whose centres lie a pipe-length
    # from the rim - by centre, every wall element next to an opening found only the lid's triangles
    # (a bend's wall read 8% inlet/outlet). The exact distance then picks among the candidates.
    edge = np.linalg.norm(pts[tri3[:, 1]] - pts[tri3[:, 0]], axis=1)
    sp, owner = sample_triangles(tris, float(np.median(edge)) if len(edge) else 1.0)
    # ...and the FACING: an element next to an opening's rim is about as close to the wall's rim
    # slivers as to the lid it lies on (an annulus's ring lid read 13% wall); the staged triangle it
    # lies on also faces the way it does, so a triangle turned away from the element is penalised by
    # up to the element's own size
    en = np.cross(pts[tri3[:, 1]] - pts[tri3[:, 0]], pts[tri3[:, 2]] - pts[tri3[:, 0]])
    en /= np.maximum(np.linalg.norm(en, axis=1, keepdims=True), 1e-300)
    tn = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    tn /= np.maximum(np.linalg.norm(tn, axis=1, keepdims=True), 1e-300)
    # EVERY PATCH OFFERS ITS OWN CANDIDATES: a wall of slivers has so many points at an opening's rim that the nearest of
    # all were the wall's alone, and a quarter of a 4 mm lid read as wall (mesh hunt, 22 Dec: a long thin pipe, a duct
    # with 0.05 mm fillets, refused as openings whose rim was lost). A patch is asked only about the elements near it.
    best_score, lab = np.full(len(cen), np.inf), np.full(len(cen), -1, dtype=np.int64)
    reach = 2.0 * float(edge.max()) if len(edge) else 0.0
    of_sample = labels[owner]
    for patch in np.unique(labels):
        own_sp, own_tri = sp[of_sample == patch], owner[of_sample == patch]
        near = np.flatnonzero(((cen >= own_sp.min(axis=0) - reach) & (cen <= own_sp.max(axis=0) + reach)).all(axis=1))
        if not len(near):
            continue
        k = min(NAMING_CANDIDATES, len(own_sp))
        _d, at = cKDTree(own_sp).query(cen[near], k=k)
        cand = own_tri[np.asarray(at).reshape(len(near), k)]
        dist = np.stack([point_triangle_distance(cen[near], tris[cand[:, c]]) for c in range(k)], axis=1)
        facing = np.abs(np.einsum("ij,ikj->ik", en[near], tn[cand]))
        score = (dist + edge[near, None] * (1.0 - facing)).min(axis=1)
        better = score < best_score[near]
        best_score[near[better]], lab[near[better]] = score[better], patch
    out: dict = {"faces": {}, "mixed": []}
    size = 0.5 * np.linalg.norm(np.cross(pts[tri3[:, 1]] - pts[tri3[:, 0]], pts[tri3[:, 2]] - pts[tri3[:, 0]]), axis=1)
    want = np.bincount(labels, 0.5 * np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1),
                       len(names))
    came = np.zeros(len(names))
    low: list[tuple[int, np.ndarray, np.ndarray, list]] = []
    for f in sorted(set(fi.tolist())):
        m = fi == f
        vals, cnt = np.unique(lab[m], return_counts=True)
        best = int(vals[np.argmax(cnt)])
        share = float(cnt.max() / cnt.sum())
        mesh.SetBCName(f - 1, names[best])
        out["faces"][int(f)] = {"name": names[best], "elements": int(cnt.sum()),
                                "share": round(share, 4)}
        came[best] += float(size[m].sum())
        if share < FACE_PURITY:
            low.append((int(f), vals, cnt, cen[m & (lab != best)].tolist()))
    off = np.abs(came - want) > PATCH_AREA * want
    out["mixed"] = [{"face": f, "names": {names[int(v)]: int(c) for v, c in zip(vals, cnt)}, "at_m": at}
                    for f, vals, cnt, at in low if off[vals].any()]
    return out


def export_gmsh(mesh, path: Path) -> dict:
    """The volume as a gmsh 2.2 ASCII file gmshToFoam reads: the boundary faces (triangles and the
    quads where a layer meets an opening) under their patch names, the volume as one physical."""
    pts = np.asarray(mesh.Coordinates(), float)
    interior = {i + 1 for i in range(mesh.GetNFaceDescriptors())
                if mesh.FaceDescriptor(i + 1).domin > 0 and mesh.FaceDescriptor(i + 1).domout > 0}
    # THE ELEMENT TABLES AS ARRAYS (Netgen's NumPy views: 1-based nodes, 0 where an element has
    # fewer than the table's width) - a Python object per element held an 8M-cell mesh's export
    # past a 20 GB slot
    vols: dict[int, np.ndarray] = {}
    a3 = mesh.Elements3D().NumPy()
    nodes3 = np.asarray(a3["nodes"], dtype=np.int64).reshape(len(a3), -1)
    n3 = (nodes3 > 0).sum(axis=1)
    for nv in np.unique(n3):
        vols[int(nv)] = nodes3[n3 == nv][:, :int(nv)] - 1
    a2 = mesh.Elements2D().NumPy()
    nodes2 = np.asarray(a2["nodes"], dtype=np.int64).reshape(len(a2), -1)
    idx2 = np.asarray(a2["index"], dtype=np.int64)
    keep = ~np.isin(idx2, list(interior)) if interior else np.ones(len(idx2), bool)
    nodes2, idx2 = nodes2[keep], idx2[keep]
    n2 = (nodes2 > 0).sum(axis=1)
    surf: dict[int, list] = {}
    for nv in np.unique(n2):
        m = n2 == nv
        surf[int(nv)] = list(zip((nodes2[m][:, :int(nv)] - 1).tolist(), idx2[m].tolist()))
    bc = {i + 1: mesh.GetBCName(i) for i in range(mesh.GetNFaceDescriptors())}
    names = sorted({bc[i] for lst in surf.values() for _v, i in lst})
    tag = {n: k + 1 for k, n in enumerate(names)}
    flipped = 0
    for k in list(vols):
        arr, n = oriented(np.asarray(vols[k]), pts, k)
        vols[k] = arr
        flipped += n
    n_el = sum(len(v) for v in surf.values()) + sum(len(v) for v in vols.values())
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$PhysicalNames\n{len(names) + 1}\n")
        for n in names:
            f.write(f'2 {tag[n]} "{n}"\n')
        f.write(f'3 {FLUID_TAG} "fluid"\n$EndPhysicalNames\n$Nodes\n{len(pts)}\n')
        np.savetxt(f, np.column_stack([np.arange(1, len(pts) + 1), pts]), fmt="%d %.14g %.14g %.14g")
        f.write(f"$EndNodes\n$Elements\n{n_el}\n")
        k = 0
        for nv in sorted(surf):
            lst = surf[nv]
            t = np.array([tag[bc[i]] for _v, i in lst], dtype=np.int64)
            conn = np.array([v for v, _i in lst], dtype=np.int64) + 1
            rows = np.column_stack([np.arange(k + 1, k + len(lst) + 1),
                                    np.full(len(lst), 2 if nv == 3 else 3), np.full(len(lst), 2),
                                    t, t, conn])
            np.savetxt(f, rows, fmt="%d")
            k += len(lst)
        for nv in sorted(vols):
            a = vols[nv]
            rows = np.column_stack([np.arange(k + 1, k + len(a) + 1), np.full(len(a), GMSH_VOLUME[nv]),
                                    np.full(len(a), 2), np.full(len(a), FLUID_TAG),
                                    np.full(len(a), FLUID_TAG), a + 1])
            np.savetxt(f, rows, fmt="%d")
            k += len(a)
        f.write("$EndElements\n")
    counts = {"tetrahedra": len(vols.get(4, ())), "prisms": len(vols.get(6, ())),
              "pyramids": len(vols.get(5, ())), "hexahedra": len(vols.get(8, ()))}
    faces = dict.fromkeys(names, 0)
    for lst in surf.values():
        for _v, i in lst:
            faces[bc[i]] += 1
    return {"cells": int(sum(counts.values())), "by_type": counts, "patch_faces": faces,
            "points": int(len(pts)), "reoriented": int(flipped), "volume_m3": cells_volume(vols, pts)}


#: the corners of each cell's faces, by the cell's count of nodes (Netgen's own order; `oriented` only mirrors it)
CELL_FACES = {4: ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)),
              5: ((0, 1, 2, 3), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)),
              6: ((0, 1, 2), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)),
              8: ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))}


def left_open(mesh) -> tuple[int, list[float], list[list[float]]]:
    """(how many faces of the cells have neither a second cell nor the surface behind them, the middle of them in m, each).
    NETGEN CAN STOP PART OF THE WAY AND HAND BACK WHAT IT HAS (a heart valve phantom, 22 Dec: "Stop meshing since too many
    attempts", 206,721 cells, no error raised, and the volume within a hair of the fluid's)."""
    a3, a2 = mesh.Elements3D().NumPy(), mesh.Elements2D().NumPy()
    cells = np.asarray(a3["nodes"], dtype=np.int64).reshape(len(a3), -1)
    skin = np.asarray(a2["nodes"], dtype=np.int64).reshape(len(a2), -1)
    many = (cells > 0).sum(axis=1)
    faces = []
    for n, corners in CELL_FACES.items():
        c = cells[many == n]
        for f in corners if len(c) else ():                    # (Netgen's table is as wide as its largest cell)
            row = np.zeros((len(c), 4), np.int64)
            row[:, :len(f)] = c[:, list(f)]
            faces.append(row)
    rows = np.concatenate(faces) if faces else np.zeros((0, 4), np.int64)
    side = np.zeros((len(skin), 4), np.int64)
    side[:, :min(4, skin.shape[1])] = skin[:, :4]
    keys, count = np.unique(np.sort(np.concatenate([rows, side]), axis=1), axis=0, return_counts=True)
    alone = keys[count == 1]
    if not len(alone):
        return 0, [], []
    pts = np.asarray(mesh.Coordinates(), float)
    used = np.unique(alone[alone > 0]) - 1
    each = [pts[row[row > 0] - 1].mean(axis=0).tolist() for row in alone]
    return len(alone), [float(v) for v in np.median(pts[used], axis=0)], each


#: how far the one run came, written as each step starts
RUN_FILE = "netgen_run.json"


def build(ws: Path, spec: dict, at: Any = None) -> tuple[Any, dict]:
    """`at(step, **facts)` is told which step starts: Netgen's process can die in one, and the runner then
    knows which and on what surface."""
    import netgen.meshing as ngm
    from netgen.meshing import MeshingParameters, MeshingStep
    from netgen.stl import STLGeometry
    from netgen_rims import leaned_normals  # beside this script

    solids = read_solids(ws / "fluid_boundary.stl")
    names = list(solids)
    tris = np.concatenate([solids[n] for n in names])
    labels = np.concatenate([np.full(len(solids[n]), i) for i, n in enumerate(names)])
    tris, labels, weld = welded(tris, labels, part=bool(spec.get("part_sheets")))
    plain = ws / "_netgen_surface.stl"
    lids = [i for i, n in enumerate(names) if n not in set(spec.get("walls") or ["wall"])]
    kw: dict[str, Any] = {"maxh": float(spec["maxh_m"]), "grading": float(spec.get("grading", 0.3)),
          "curvaturesafety": float(spec.get("curvature_safety", 2.0)),
          "segmentsperedge": float(spec.get("segments_per_edge", 1.0)),
          "yangle": float(spec.get("feature_angle") or 30.0),
          "contyangle": float(spec.get("continue_angle", 20.0)),
          "edgecornerangle": float(spec.get("corner_angle", 60.0)),
          "closeedgefac": float(spec.get("close_edge_factor", 2.0)),
          "minedgelen": float(spec["min_edge"]), "optsteps3d": int(spec.get("opt_steps_3d", 3)),
          "perfstepsend": MeshingStep.MESHSURFACE}
    size_file = ws / "netgen_size.txt"
    if size_file.exists():
        kw["meshsizefilename"] = str(size_file)
    # EVERY OPENING'S RIM AN EDGE: Netgen splits the STL into faces at edges sharper than yangle;
    # an opening whose lid meets the wall at a shallower angle (a flared mouth, a ring lid on a
    # chamfer) shares a face with the wall and cannot be named. The normals written beside such a rim
    # are leaned over so that it is an edge (netgen_rims). A face that still lies on two patches stops the
    # run there, with the place.
    at = at or (lambda step, **facts: None)
    at("surface", edges_not_of_two=weld["edges_not_of_two"], at_m=weld.get("not_of_two_at") or [])
    angle = kw["yangle"]
    kw["contyangle"] = min(kw["contyangle"], angle * 0.66)
    normals, leaned = leaned_normals(tris, labels, lids, angle)
    write_plain_stl(plain, tris, normals)
    mp = MeshingParameters(**kw)
    geo = STLGeometry(str(plain))
    mesh = geo.GenerateMesh(mp=mp)
    naming = {**name_faces(mesh, tris, labels, names), "edge_angle": angle, "rim_normals_leaned": leaned,
              "weld": {k: v for k, v in weld.items() if k != "not_of_two_at"}}
    if naming["mixed"]:
        return mesh, {"naming": naming, "walls": [], "ports": []}
    walls = [n for n in names if n in set(spec.get("walls") or ["wall"])]
    ports = [n for n in names if n not in walls]
    layers = []
    n_layers = int(spec.get("layers") or 0)
    if n_layers > 0 and walls:
        first, growth = float(spec["first_layer_m"]), float(spec.get("growth", 1.2))
        thick = [first * growth ** k for k in range(n_layers)]
        layers = [ngm.BoundaryLayerParameters(
            boundary="|".join(walls), thickness=thick, domain=".*", outside=False,
            project_boundaries=("|".join(ports) or None),
            limit_growth_vectors=bool(spec.get("limit_growth", True)))]
    at("volume")
    mp3 = MeshingParameters(mp, perfstepsstart=int(spec.get("volume_start_step", 5)),
                            perfstepsend=int(spec.get("volume_end_step", 7)))
    geo.GenerateMesh(mp=mp3, mesh=mesh, boundary_layers=layers)
    return mesh, {"naming": naming, "walls": walls, "ports": ports,
                  "fluid_m3": enclosed_volume(tris) if not weld["edges_not_of_two"] else None}


def main(argv: list[str]) -> int:
    """Build the plan, once. RUN_FILE is written as each step starts, so what was reached is known however the process ends."""
    ws = Path(argv[1])
    t0 = time.time()
    spec = json.loads((ws / "netgen_spec.json").read_text())
    out = ws / RUN_FILE
    entry: dict = {k: spec.get(k) for k in ("layers", "feature_angle")}

    def at(step: str, **facts: Any) -> None:
        entry.update(step=step, **facts)
        out.write_text(json.dumps(entry, indent=1))
    rc = 2
    (ws / "mesh_volume.msh").unlink(missing_ok=True)
    try:
        mesh, info = build(ws, spec, at)
        entry.update(naming=info["naming"])
        if mixed := info["naming"]["mixed"]:
            entry.update(ok=False, at_m=[p for m in mixed for p in m["at_m"]], why=(
                "a surface face lies on two patches ("
                + "; ".join(" and ".join(f"{n:,} triangles on {name}" for name, n in m["names"].items()) for m in mixed[:4])
                + "): the rim between them was not kept as an edge"))
            rc = 3
        elif len(mesh.Elements3D()) == 0:
            entry.update(ok=False, why="Netgen made no volume elements")
        else:
            entry.update(export_gmsh(mesh, ws / "mesh_volume.msh"), ok=True, fluid_m3=info["fluid_m3"])
            rc = 0
            filled = entry["volume_m3"] / info["fluid_m3"] if info["fluid_m3"] else 1.0
            if filled < MIN_FILLED:
                (ws / "mesh_volume.msh").unlink()
                entry.update(ok=False, why=f"Netgen's cells fill only {filled:.0%} of the fluid ("
                             f"{', '.join(f'{n:,} {t}' for t, n in entry['by_type'].items() if n)})")
                rc = 2
            elif (gap := left_open(mesh))[0]:
                (ws / "mesh_volume.msh").unlink()
                entry.update(ok=False, open_faces=gap[0], at_m=gap[2], why=(
                    f"Netgen stopped before the fluid was full: {gap[0]:,} faces of its cells have nothing behind them, near ("
                    + ", ".join(f"{1e3 * v:.4g}" for v in gap[1]) + ") mm"))
                rc = 2
    except Exception as exc:  # noqa: BLE001 - reported: the build stops with it
        entry.update(ok=False, why=f"{type(exc).__name__}: {exc}"[:600])
        rc = 2
    entry["seconds"] = round(time.time() - t0, 1)
    out.write_text(json.dumps(entry, indent=1))
    print("[netgen] " + json.dumps({x: entry.get(x) for x in ("ok", "why", "cells", "by_type", "seconds")}), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
