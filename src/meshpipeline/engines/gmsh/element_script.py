# Responsibility: OPUS'S OWN SCRIPT ON THE ELEMENTS OF A FINISHED SHEET (VER-shmark11; the pipeline's step 9): what the script is given of the
#   sheet round its places, and what it leaves put in the mesh.
# Owns: what is wrong with what came back, said with its place: an edge of a kept element left bare or held by more elements than
#   before, a new edge that ends off the sheet's own rim, an area that is not the one taken out, an element folded over.
# Boundaries: never changes an element the script did not name. Whether the new elements lie on the part and are no worse than the
#   mesh allows is every region tool's own check (gmsh/shell_region_tools.apply_tool). The script runs in the jail alone. Lengths mm.
# Collaborates with: sandbox/picture_jail.run_cells (the box), engines/shell_mark.py (a place changed), engineer/finished_spot.py
#   (what Opus reads of it).
from __future__ import annotations

import io
import json
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines.gmsh import shell_region_tools as RT
from meshpipeline.engines.spot_cells import Looked, NotTaken, told

TOOL = "script"
#: a new edge stands on the sheet's own rim when it is off it by less than this share of its length (an edge on a curve it
#: follows is off by an eighth of its angle); the new elements cover the area taken out within the same share of it
OFF = 0.1


def _at(p: np.ndarray) -> str:
    return "(" + ", ".join(f"{float(x):.4g}" for x in p) + ") mm"


def _edges(els: Iterable[Any]) -> np.ndarray:
    """Every element's sides, (n, 2), the lower node first."""
    got = [np.stack([e, np.roll(e, -1, axis=1)], axis=2).reshape(-1, 2) for c in els if len(e := np.asarray(c, np.int64))]
    return np.sort(np.vstack(got), axis=1) if got else np.zeros((0, 2), np.int64)


def _count(keys: np.ndarray, of: np.ndarray) -> np.ndarray:
    """How often each of `of` is among `keys`."""
    u, n = np.unique(keys, return_counts=True)
    at = np.minimum(np.searchsorted(u, of), max(len(u) - 1, 0))
    return np.where(u[at] == of, n[at], 0) if len(u) else np.zeros(len(of), np.int64)


def _areas(P: np.ndarray, els: Iterable[Any]) -> float:
    out = 0.0
    for c in els:
        e = np.asarray(c, np.int64)
        if len(e):
            for k in range(1, e.shape[1] - 1):
                out += 0.5 * float(np.linalg.norm(np.cross(P[e[:, k]] - P[e[:, 0]], P[e[:, k + 1]] - P[e[:, 0]]), axis=1).sum())
    return out


def off_lines(P: np.ndarray, seg: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(how far each point is from the nearest of the straight pieces (k, 2, 3), which piece that is)."""
    if not len(seg):
        return np.full(len(P), np.inf), np.zeros(len(P), np.int64)
    a, ab = seg[:, 0], seg[:, 1] - seg[:, 0]
    far, which = np.empty(len(P)), np.empty(len(P), np.int64)
    for i, p in enumerate(P):
        t = np.clip(np.einsum("kj,kj->k", p - a, ab) / np.maximum(np.einsum("kj,kj->k", ab, ab), 1e-300), 0.0, 1.0)
        d = np.linalg.norm(p - a - t[:, None] * ab, axis=1)
        which[i] = int(np.argmin(d))
        far[i] = float(d[which[i]])
    return far, which


def given(mesh: Any, area: list[int]) -> dict[str, bytes]:
    """The files the script's process reads: the sheet's elements, which are at the places, and their shapes."""
    from meshpipeline.engines import shell_quality as SQ
    conn = RT._conn(mesh)
    past = np.asarray(SQ.nastran_past(mesh), bool)
    worst = []
    for e in area:
        P = mesh.xyz[conn[e]]
        a, b = np.roll(P, 1, axis=0) - P, np.roll(P, -1, axis=0) - P
        cos = np.einsum("ij,ij->i", a, b) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-300)
        ang = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
        worst.append([round(float(ang.min()), 1), round(float(ang.max()), 1)])
    buf = io.BytesIO()
    np.savez(buf, P=mesh.xyz, conn=np.concatenate([np.asarray(c, np.int64) for c in conn]), size=np.array([len(c) for c in conn]),
             spot=np.asarray(area, np.int64))
    return {"elements.npz": buf.getvalue(),
            "spot.json": json.dumps({"angles_deg": worst, "past_a_limit": [bool(past[e]) for e in area]}).encode()}


def _ran(code: str, mesh: Any, area: list[int], part: str, cores: int) -> tuple[dict[str, np.ndarray], str]:
    from meshpipeline.sandbox import picture_jail as JAIL
    with tempfile.TemporaryDirectory(prefix="hx-elements-") as d:
        keep = Path(d) / "mesh.npz"
        ran = JAIL.run_cells(code, given(mesh, area), keep, cad=part, cores=cores)
        said = ran.printed.strip()
        if not ran.ok:
            raise NotTaken(f"the script did not run through: {ran.error.strip()}" + (f"\nit printed: {said}" if said else ""))
        with np.load(keep, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}, said


def _put(mesh: Any, cad: Any, got: dict[str, np.ndarray]) -> tuple[Any, list[int], str]:
    """(the mesh with the change in it, its new and changed elements, what was done), or NotTaken."""
    conn, n0, nq = RT._conn(mesh), len(mesh.xyz), len(mesh.quads)
    P = np.asarray(got["P"], float).reshape(-1, 3)
    if len(P) < n0:
        raise NotTaken(f"NODES has {len(P)} rows and the mesh has {n0}: add rows after them, take none away")
    if not np.isfinite(P).all():
        raise NotTaken("NODES holds points that are not numbers")
    gone = np.unique(np.asarray(got["gone"], np.int64))
    if len(gone) and (gone[0] < 0 or gone[-1] >= len(conn)):
        raise NotTaken(f"GONE names element {int(gone[-1] if gone[-1] >= len(conn) else gone[0])}: ELEMENTS has {len(conn)}")
    new = [r.tolist() for r in np.split(np.asarray(got["V"], np.int64), np.cumsum(got["size"])[:-1])] if len(got["size"]) else []
    for i, c in enumerate(new):
        if len(c) not in (3, 4) or len(set(c)) != len(c) or min(c) < 0 or max(c) >= len(P):
            raise NotTaken(f"NEW[{i}] is {c}: each is 3 or 4 different rows of NODES")
    scale = float(np.ptp(mesh.xyz, axis=0).max())
    moved = np.flatnonzero(np.linalg.norm(P[:n0] - mesh.xyz, axis=1) > 1e-9 * scale)
    if not len(gone) and not new and not len(moved):
        raise Looked("GONE and NEW are empty and no node was moved")

    out_, on = frozenset(gone.tolist()), np.zeros(len(P), bool)
    on[moved] = True
    q, t = np.asarray(mesh.quads, np.int64).reshape(-1, 4), np.asarray(mesh.trias, np.int64).reshape(-1, 3)
    stay = np.ones(len(conn), bool)
    stay[gone] = False
    kept = (q[stay[:nq]], t[stay[nq:]])
    took = (q[~stay[:nq]], t[~stay[nq:]])
    put = (np.array([c for c in new if len(c) == 4], np.int64).reshape(-1, 4), np.array([c for c in new if len(c) == 3], np.int64).reshape(-1, 3))
    key = lambda e: e[:, 0] * len(P) + e[:, 1]                                             # noqa: E731
    E = np.unique(np.vstack([_edges(took), _edges(put)]), axis=0) if len(gone) or new else np.zeros((0, 2), np.int64)
    if len(E):
        was, k, now = (_count(key(_edges(x)), key(E)) for x in ((q, t), kept, (*kept, *put)))
        for bad, said in (((k > 0) & (now < was), "no new element meets the kept one"),
                          ((k > 0) & (now > was), "more elements meet than met there before")):
            if bad.any():
                e = E[np.flatnonzero(bad)[0]]
                raise NotTaken(f"{int(bad.sum())} edge(s) round what was taken out do not fit: {said} at the edge of nodes {e.tolist()} "
                               f"near {_at(P[e].mean(axis=0))}")
        for held, lines, said in (((k == 0) & (now == 1), (was == 1), "an open edge off the sheet's own rim"),
                                  ((k == 0) & (now > 2), (was > 2), "more than two elements meet where no walls met")):
            e = E[held]
            if not len(e):
                continue
            long = np.linalg.norm(P[e[:, 1]] - P[e[:, 0]], axis=1)
            Q = np.concatenate([P[e[:, 0]], P[e].mean(axis=1), P[e[:, 1]]])
            old = E[lines]
            old = old[(old < n0).all(axis=1)]
            far = off_lines(Q, mesh.xyz[old])[0]
            if cad is not None and hasattr(cad, "to_rim") and now[held][0] == 1 and (far > OFF * np.tile(long, 3)).any():
                rim = cad.to_rim(Q, sorted({int(f) for f in cad.faces_at(Q)}))
                far = far if rim is None else np.minimum(far, np.linalg.norm(rim - Q, axis=1))
            bad = (far > OFF * np.tile(long, 3)).reshape(3, -1).any(axis=0)
            if bad.any():
                j = int(np.flatnonzero(bad)[0])
                raise NotTaken(f"the new elements leave {int(bad.sum())} such edge(s): {said}, nodes {e[j].tolist()} near "
                               f"{_at(P[e[j]].mean(axis=0))}")
    a0, a1 = _areas(mesh.xyz, took), _areas(P, put)
    if abs(a1 - a0) > OFF * max(a0, a1):
        raise NotTaken(f"the new elements cover {a1:.4g} mm2 where {a0:.4g} mm2 was taken out")

    reg = out_ or frozenset(range(len(conn)))
    put_ = [RT._orient(mesh, reg, x.tolist(), P) for x in put]
    out, ids, _re = RT._rebuild(mesh, out_, P[n0:], put_[0], put_[1], {int(v): P[v] for v in moved})
    _own_walls(mesh, out, ids, sorted(out_) or list(range(len(conn))))
    c1 = RT._conn(out)
    touched = sorted({*ids, *(RT.changed_elements(mesh, out)[0])})
    for e in touched:
        X = out.xyz[c1[e]]
        if RT._min_jac(X, RT._normal(X)) <= 0:
            raise NotTaken(f"an element is folded over near {_at(X.mean(axis=0))}")
    out._keep = {int(v) for e in touched for v in c1[e]}         # (the script's nodes stay where it put them)
    return out, touched, (f"your script took {len(gone)} elements out and put {len(new)} in"
                          + (f", {len(moved)} nodes moved" if len(moved) else ""))


def _own_walls(mesh: Any, out: Any, ids: list[int], like: list[int]) -> None:
    """Each new element is of the wall, part and groups of the nearest element taken out."""
    from scipy.spatial import cKDTree
    if not ids:
        return
    c0, c1 = RT._conn(mesh), RT._conn(out)
    near = np.asarray(like)[cKDTree([mesh.xyz[c0[e]].mean(axis=0) for e in like]).query([out.xyz[c1[e]].mean(axis=0) for e in ids])[1]]
    for e, w in zip(ids, near.tolist(), strict=True):
        out.wall[e], out.mid[e], out.part[e] = mesh.wall[w], mesh.mid[w], mesh.part[w]
        if out.varies is not None:
            out.varies[e] = mesh.varies[w]
        if out.zoffs is not None:
            out.zoffs[e] = mesh.zoffs[w]
    for g, es in mesh.groups.items():
        mine = {int(e) for e in np.asarray(es).ravel()}
        drop = {e for e, w in zip(ids, near.tolist(), strict=True) if w not in mine}
        out.groups[g] = np.asarray([e for e in out.groups[g].tolist() if e not in drop], dtype=np.int64)
    if out.node_wall is not None:
        at = np.unique([v for e in ids for v in c1[e]])
        far, k = cKDTree(mesh.xyz).query(out.xyz[at])
        out.node_wall[at] = np.asarray(mesh.node_wall)[k]


def run_one(mesh: Any, cad: Any, args: dict[str, Any]) -> RT.ToolResult:
    """The script on the elements `area` of the sheet, as every region tool gives its result; `mesh` is never changed."""
    printed = ""
    try:
        got, printed = _ran(str(args.get("code") or ""), mesh, sorted(RT._ids(args.get("area") or [])), str(args.get("part") or ""),
                            int(args.get("cores") or 1))
        out, touched, said = _put(mesh, cad, got)
    except NotTaken as why:
        return RT.ToolResult(False, mesh, note=told(str(why), printed, why.looked))
    return RT.ToolResult(True, out, touched=touched, facts={"laid": TOOL}, note=said + (f"; it printed: {printed}" if printed else ""))


__all__ = ["NotTaken", "TOOL", "given", "off_lines", "run_one"]
