# Responsibility: OPUS'S OWN SCRIPT ON A PART WITH NO CAD SOLID (Areen, 22 Dec: "at any stop, on any step, for any reason"):
#   a file of loose faces, or one read from triangles. gmsh has no solid of ours for the script's mesh to go on, so the mesh
#   itself becomes the part: every facet of its skin takes the number of the file's face it lies on.
# Owns: what the script is given of a triangle file, whose face each facet is, and what the mesh holds against the file.
# Boundaries: the script runs only in the jail (sandbox/picture_jail); what comes back is numbers. Nothing is taken in
#   silence: faces of the file that are not on the mesh and skin the script added are named with their area and place.
# Collaborates with: engineer/gmsh_script (the run and the checks shared with a CAD solid), engineer/surface_remesh (a
#   model made from triangles, whose shape this one takes).
from __future__ import annotations

from typing import Any

import numpy as np

from meshpipeline.sandbox.picture_jail import Refused

Faces = dict[int, tuple[np.ndarray, np.ndarray]]
#: a facet lies on a face of the file when it stands off it by less than this share of its own longest edge (an element
#: on a curve it follows stands off by an eighth of its angle)
OFF = 0.1
#: a mesh with less than this share of the file's faces on it is of some other part
MOST = 0.5
#: this many of the faces that are not on it are named, the largest first
NAMED = 6


def needed(gmsh) -> bool:
    """Whether the model has no CAD solid a script's mesh could go on."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    return not gmsh.model.getEntities(3) or from_triangles(gmsh)


def drawn(gmsh) -> tuple[Faces, dict[int, tuple[float, list[int]]]]:
    """(every face of the file as triangles, its solids as {number: (mm3, faces)}) as the model stands."""
    from meshpipeline.engineer.gmsh_facts import kernel_triangles
    from meshpipeline.engineer.gmsh_prep import from_triangles
    model = gmsh.model
    if not from_triangles(gmsh):
        x = model.getBoundingBox(-1, -1)
        return kernel_triangles(gmsh, float(np.linalg.norm(np.subtract(x[3:], x[:3]))))[0], {}
    tags, xyz, _ = model.mesh.getNodes()
    order = np.argsort(tags)
    P, tags = np.asarray(xyz).reshape(-1, 3)[order], np.asarray(tags, dtype=np.int64)[order]
    faces: Faces = {}
    for _d, f in model.getEntities(2):
        n = np.asarray(model.mesh.getElementsByType(2, f)[1], dtype=np.int64).reshape(-1, 3)
        if len(n):
            used, t = np.unique(np.searchsorted(tags, n), return_inverse=True)
            faces[f] = (P[used], np.asarray(t).reshape(-1, 3))
    solids = {}
    for _d, v in model.getEntities(3):
        on = sorted({abs(int(s)) for _f, s in model.getBoundary([(3, v)], combined=False, oriented=False)} & set(faces))
        solids[v] = (_held(faces, on), on)
    return faces, solids


def _held(faces: Faces, on: list[int]) -> float:
    """The volume these faces close round, mm3 (wound one way by their own edges first)."""
    from meshpipeline.cad.ingest.surface import _consistent_flips
    from meshpipeline.cad.triangle_solid import weld
    x, t = weld(np.concatenate([faces[f][0][faces[f][1]] for f in on]))
    turned = np.asarray(_consistent_flips(t)).astype(bool)
    t[turned] = t[turned][:, [0, 2, 1]]
    p = x[t] - x.mean(axis=0)
    return abs(float(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])).sum()) / 6.0)


def given(faces: Faces, solids: dict[int, tuple[float, list[int]]]) -> dict[str, np.ndarray]:
    """A triangle file as the script's process reads it: points once each, triangles, the face of each, the solids' faces."""
    X = np.concatenate([p for p, _t in faces.values()])
    P, back = np.unique(X, axis=0, return_inverse=True)
    n = np.cumsum([0, *(len(p) for p, _t in faces.values())])
    T = np.asarray(back).ravel()[np.concatenate([t + a for (_p, t), a in zip(faces.values(), n[:-1], strict=True)])]
    return {"P": P, "T": T, "F": np.concatenate([np.full(len(t), f) for f, (_p, t) in faces.items()]),
            "solids": np.array([(v, f) for v, (_h, on) in solids.items() for f in on], dtype=np.int64).reshape(-1, 2)}


def back(z: dict[str, np.ndarray]) -> tuple[Faces, dict[int, tuple[float, list[int]]]]:
    """What drawn() gave, from the numbers kept of it (engineer/gmsh_script.given)."""
    faces: Faces = {}
    for f in np.unique(z["F"]).tolist():
        used, t = np.unique(z["T"][z["F"] == f], return_inverse=True)
        faces[int(f)] = (z["P"][used], np.asarray(t).reshape(-1, 3))
    return faces, {int(v): (float(h), [int(f) for w, f in z["solids"].tolist() if w == v]) for v, h in z["held"].tolist()}


def _cells(z: dict[str, np.ndarray]) -> tuple[np.ndarray, list[tuple[int, int, np.ndarray]]]:
    """(points, [(the script's volume, gmsh's element type, corners as rows of the points)])."""
    from meshpipeline.engineer.gmsh_script import NODES
    P, tags = z["xyz"].reshape(-1, 3), z["node_tags"].astype(np.int64)
    if not np.isfinite(P).all():
        raise Refused("the script's mesh holds points that are not numbers")
    order = np.argsort(tags)
    ents, out = z["entities"].reshape(-1, 2), []
    for i, kind, a, b in z["blocks"].reshape(-1, 4).tolist():
        if int(ents[i][0]) != 3:
            continue
        if kind not in NODES:
            raise Refused(f"the script made elements of gmsh type {kind}: only linear ones are taken")
        at = order[np.searchsorted(tags, z["conn"][a:b].astype(np.int64), sorter=order)]
        out.append((int(ents[i][1]), kind, at.reshape(-1, NODES[kind])))
    return P, out


def _skin(cells: list[tuple[int, int, np.ndarray]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(facets as four corners, a triangle's last one twice; the volume of each; the volume behind it, -1 on the
    outside) of every facet that bounds a volume."""
    from meshpipeline.engineer.pictures import _CELL_FACES
    Q, V = [], []
    for v, _kind, c in cells:
        for f in _CELL_FACES[c.shape[1]]:
            Q.append(c[:, [*f, f[-1]][:4]])
            V.append(np.full(len(c), v))
    q, v = np.vstack(Q), np.concatenate(V)
    # (a triangle's fourth corner is one of its three, and the element behind it may repeat another one)
    same = np.sort(q, axis=1)
    three = q[:, 2] == q[:, 3]
    same[three] = np.column_stack([np.sort(q[three, :3], axis=1), np.full(int(three.sum()), -1)])
    _u, first, inv, n = np.unique(same, axis=0, return_index=True, return_inverse=True, return_counts=True)
    if (n > 2).any():
        x = int(first[np.argmax(n > 2)])
        raise Refused(f"the script's mesh has {int((n > 2).sum())} facet(s) with more than two elements on them "
                           f"(its volume {int(v[x])} lies over itself)")
    inv = np.asarray(inv).ravel()
    low, high = np.full(len(n), np.iinfo(np.int64).max), np.full(len(n), -1)
    np.minimum.at(low, inv, v)
    np.maximum.at(high, inv, v)
    keep = np.flatnonzero((n == 1) | (low != high))
    mine = v[first[keep]]
    return q[first[keep]], mine, np.where(n[keep] == 1, -1, np.where(low[keep] == mine, high[keep], low[keep]))


def _surface(P: np.ndarray, T: np.ndarray) -> Any:
    import pyvista as pv
    return pv.PolyData(P, np.column_stack([np.full(len(T), 3), T]).ravel())


def _tris(q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the facets as triangles, the facet of each)."""
    four = np.flatnonzero(q[:, 2] != q[:, 3])
    return np.vstack([q[:, :3], q[four][:, [0, 2, 3]]]), np.concatenate([np.arange(len(q)), four])


def _area(P: np.ndarray, T: np.ndarray) -> np.ndarray:
    return 0.5 * np.linalg.norm(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), axis=1)


def faces_of(P: np.ndarray, q: np.ndarray, faces: Faces) -> tuple[np.ndarray, float, dict[int, float]]:
    """(the file's face under each facet, -1 for one that lies on none; the share of the file's area that is on the
    facets; the area of each face that is not)."""
    Pd = np.concatenate([p for p, _t in faces.values()])
    n = np.cumsum([0, *(len(p) for p, _t in faces.values())])
    Td = np.concatenate([t + a for (_p, t), a in zip(faces.values(), n[:-1], strict=True)])
    Fd = np.concatenate([np.full(len(t), f) for f, (_p, t) in faces.items()])
    X = P[q]
    edge = np.linalg.norm(X - np.roll(X, -1, axis=1), axis=2).max(axis=1)
    mid = np.where((q[:, 2] == q[:, 3])[:, None], X[:, :3].mean(axis=1), X.mean(axis=1))
    k, at = _surface(Pd, Td).find_closest_cell(mid, return_closest_point=True)
    own = np.where(np.linalg.norm(at - mid, axis=1) <= OFF * edge, Fd[k], -1)
    # and the other way: which of the file's own triangles the skin lies on, cut to the facets' size
    T, of = _tris(q)
    a, c = _area(Pd, Td), Pd[Td].mean(axis=1)
    cuts = np.clip(np.ceil(np.sqrt(a / max(float(np.median(_area(P, T))), 1e-300))), 1, 12).astype(int)
    pts, w, who = [], [], []
    for m in np.unique(cuts):
        i, j = np.meshgrid(np.arange(m), np.arange(m), indexing="ij")
        i, j = i[i + j < m] + 1 / 3, j[i + j < m] + 1 / 3
        on = np.flatnonzero(cuts == m)
        A, B, C = (Pd[Td[on, x]][:, None] for x in range(3))
        u, v = (i / m)[None, :, None], (j / m)[None, :, None]
        pts.append((A + u * (B - A) + v * (C - A)).reshape(-1, 3))
        w.append(np.repeat(a[on] / len(i), len(i)))
        who.append(np.repeat(Fd[on], len(i)))
    del c
    x, w_, who_ = np.concatenate(pts), np.concatenate(w), np.concatenate(who)
    k, at = _surface(P, T).find_closest_cell(x, return_closest_point=True)
    off = np.linalg.norm(at - x, axis=1) > OFF * edge[of[k]]
    miss = {int(f): float(w_[off & (who_ == f)].sum()) for f in np.unique(who_[off])}
    return own, 1.0 - float(w_[off].sum()) / float(w_.sum()), miss


def _patches(q: np.ndarray, own: np.ndarray) -> np.ndarray:
    """The facets that lie on no face of the file, each piece of them its own new face number."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    new = np.flatnonzero(own < 0)
    if len(new):
        e = np.sort(np.stack([q[new], np.roll(q[new], -1, axis=1)], axis=2).reshape(-1, 2), axis=1)
        of = np.repeat(np.arange(len(new)), 4)
        real = e[:, 0] != e[:, 1]
        _u, side = np.unique(e[real], axis=0, return_inverse=True)
        side = np.asarray(side).ravel()
        _n, piece = connected_components(coo_matrix((np.ones(len(side)), (of[real], side + len(new))),
                                                    shape=(len(new) + int(side.max()) + 1,) * 2), directed=False)
        _u, piece = np.unique(piece[:len(new)], return_inverse=True)
        own = own.copy()
        own[new] = max(int(own.max()), 0) + 1 + np.asarray(piece).ravel()
    return own


def _whose(q: np.ndarray, vol: np.ndarray, own: np.ndarray, area: np.ndarray, held: dict[int, float],
           solids: dict[int, tuple[float, list[int]]]) -> dict[int, int]:
    """{the script's volume: ours}: the solid of the file most of its skin lies on; with none in the file, by size."""
    if not solids:
        return {v: i + 1 for i, v in enumerate(sorted(held, key=lambda v: -held[v]))}
    part = {f: v for v, (_h, on) in solids.items() for f in on}
    to = {}
    for v in held:
        votes: dict[int, float] = {}
        for f in np.unique(own[vol == v]).tolist():
            if f in part:
                votes[part[f]] = votes.get(part[f], 0.0) + float(area[(vol == v) & (own == f)].sum())
        if not votes:
            raise Refused(f"the script's volume {v} lies on none of the part's faces")
        to[v] = max(votes, key=lambda k: votes[k])
    return to


def put(gmsh, z: dict[str, np.ndarray], faces: Faces, solids: dict[int, tuple[float, list[int]]]) -> str:
    """The script's volume mesh made the model, checked against the file first (judged). What it holds and what it does not, in
    words; raises with why, the model then as it was."""
    got = judged(z, faces, solids)
    _model(gmsh, *(got[k] for k in ("P", "cells", "q", "own", "vol", "behind")))
    return got["said"]


def judged(z: dict[str, np.ndarray], faces: Faces, solids: dict[int, tuple[float, list[int]]]) -> dict[str, Any]:
    """The script's volume mesh against the file: the model it makes, and in `said` what it holds and what it does not. Raises
    with why; it needs no gmsh, so it is the same check wherever it is asked."""
    from meshpipeline.engineer.gmsh_facts import _AS_TETS
    from meshpipeline.engineer.gmsh_script import VOLUME_SHARE, chords
    P, cells = _cells(z)

    def measured(cells: list[tuple[int, int, np.ndarray]]) -> dict[int, float]:
        held: dict[int, float] = {}
        for v, _kind, c in cells:
            for a, b, d, e in _AS_TETS[c.shape[1]]:
                x = P[c[:, [a, b, d, e]]]
                held[v] = held.get(v, 0.0) + abs(float(np.einsum(
                    "ij,ij->i", x[:, 1] - x[:, 0], np.cross(x[:, 2] - x[:, 0], x[:, 3] - x[:, 0])).sum())) / 6.0
        return held

    q, vol, behind = _skin(cells)
    own, share, miss = faces_of(P, q, faces)
    T, of = _tris(q)
    area = np.bincount(of, _area(P, T), minlength=len(q))
    to = _whose(q, vol, own, area, measured(cells), solids)
    cells = [(to[v], kind, c) for v, kind, c in cells]
    held = measured(cells)
    if lost := [v for v in solids if v not in held]:
        raise Refused("the script's mesh leaves out " + ", ".join(f"P{v} ({solids[v][0]:.5g} mm3, faces " + ", ".join(f"F{f}" for f in solids[v][1][:NAMED]) + ")" for v in lost),
                      [np.concatenate([faces[f][0] for f in solids[v][1]]).mean(axis=0).round(4).tolist() for v in lost])
    for v, (was, _on) in solids.items():
        if abs(held[v] - was) > VOLUME_SHARE * was and abs(held[v] - was + chords(
                P, [c for w, _k, c in cells if w == v], [q[own == f] for f in np.unique(own[own >= 0])])) > VOLUME_SHARE * was:
            raise Refused(f"the script's mesh of P{v} holds {held[v]:.6g} mm3 where its triangles hold {was:.6g} mm3")
    if share < MOST:
        raise Refused(f"only {100 * share:.3g}% of the area of the file's faces lies on the script's mesh: it is not "
                           "this part")
    if len(set(to.values())) < len(to):          # (the script cut one solid in several: what stood between them is inside now)
        q, vol, behind = _skin(cells)
        own, share, miss = faces_of(P, q, faces)
    else:
        vol, behind = (np.array([to.get(int(v), -1) for v in x], dtype=np.int64) for x in (vol, behind))
    named = own.copy()
    own = _patches(q, own)
    T, of = _tris(q)
    area = np.bincount(of, _area(P, T), minlength=len(q))
    said = [("" if solids else "the file had no solid; ") + "the script's mesh holds "
            + ", ".join(f"P{v} {held[v]:.6g} mm3" for v in sorted(held)[:NAMED]) + (" and more" if len(held) > NAMED else ""),
            f"{100 * share:.4g}% of the area of the file's faces is on it"]
    whole = float(sum(_area(p, t).sum() for p, t in faces.values()))
    if gone := sorted(((a, f) for f, a in miss.items() if a > 1e-4 * whole), reverse=True):
        said.append("not on it: " + ", ".join(f"F{f} ({a:.4g} mm2 of it)" for a, f in gone[:NAMED])
                    + (f" and {len(gone) - NAMED} more" if len(gone) > NAMED else ""))
    if (named < 0).any():
        new = sorted(((float(area[own == f].sum()), int(f)) for f in np.unique(own[named < 0])), reverse=True)
        said.append("the script closed it with " + ", ".join(
            f"F{f} ({a:.4g} mm2, at " + "({:.4g}, {:.4g}, {:.4g}))".format(*P[q[own == f]].mean(axis=(0, 1))) for a, f in new[:NAMED])
            + (f" and {len(new) - NAMED} more" if len(new) > NAMED else "") + ", which the file does not have: tell the user")
    return {"P": P, "cells": cells, "q": q, "own": own, "vol": vol, "behind": behind, "said": "; ".join(said)}


def _model(gmsh, P: np.ndarray, cells: list[tuple[int, int, np.ndarray]], q: np.ndarray, own: np.ndarray, vol: np.ndarray,
           behind: np.ndarray) -> None:
    """The model made anew: a surface for each face number, a volume for each solid, the mesh on them."""
    from meshpipeline.engineer.gmsh_prep import MADE
    from meshpipeline.engineer.surface_remesh import _shells
    model = gmsh.model
    name = model.getCurrent()
    model.remove()
    model.add(name)
    done = np.zeros(len(P), dtype=bool)
    three = q[:, 2] == q[:, 3]
    faces = np.unique(own).tolist()
    for f in faces:
        model.addDiscreteEntity(2, f)
        mine = np.unique(q[own == f])
        new = mine[~done[mine]]
        done[new] = True
        model.mesh.addNodes(2, f, (new + 1).tolist(), P[new].ravel().tolist())
    for f in faces:
        for kind, on in ((2, q[(own == f) & three][:, :3]), (3, q[(own == f) & ~three])):
            if len(on):
                model.mesh.addElementsByType(f, kind, [], (on + 1).ravel().tolist())
    model.mesh.createTopology(False, True)      # (never cut into simply connected pieces: a face keeps its one number)
    T, of = _tris(q)
    for v in sorted({v for v, _k, _c in cells}):
        on = (vol == v) | (behind == v)
        loops = [model.geo.addSurfaceLoop(g) for g in _shells(P, T[on[of]], own[of][on[of]], np.unique(own[on]).tolist())]
        model.geo.addVolume(loops, v)
    model.geo.synchronize()
    for v, _kind, c in cells:
        inside = np.unique(c)
        inside = inside[~done[inside]]
        done[inside] = True
        model.mesh.addNodes(3, v, (inside + 1).tolist(), P[inside].ravel().tolist())
    for v, kind, c in cells:
        model.mesh.addElementsByType(v, kind, [], (c + 1).ravel().tolist())
    model.setAttribute(MADE, ["1"])
