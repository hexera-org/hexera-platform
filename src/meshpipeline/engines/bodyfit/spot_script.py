# Responsibility: OPUS'S OWN SCRIPT AT A SPOT OF A FINISHED FLOW MESH, as one more tool of the local rework: the cells round
#   the spot handed to it (engines/spot_cells), what it leaves written back as an OpenFOAM mesh, and the record every other
#   rework gives (engines/bodyfit/local_rework.rework), so that the same checks and the same words follow it.
# Owns: which cells the spot is and which go with it, what the script reads of how bad they are, the mesh put together,
#   and the meshes that cannot be changed in place, with why (unfit).
# Boundaries: whether the change stays is checkMesh's (engines/bodyfit/spot_rework) and local_rework._worse's, as for every
#   rework. Any OpenFOAM mesh of one region takes it, whatever mesher made it.
# Collaborates with: engines/bodyfit/spot_rework.py (runs it on the small mesh), engines/spot_cells.py, spot_mesh.py.
from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines import spot_cells as SC
from meshpipeline.engines.bodyfit import spot_mesh as SP

logger = logging.getLogger(__name__)
TOOL = "script"
#: patches whose faces are told apart by their order, two sides together: a new face on one would unpair them
PAIRED = ("cyclic", "cyclicAMI", "cyclicACMI", "cyclicSlip", "mapped", "mappedWall", "mappedPatch", "processor", "processorCyclic")


def how_many(pm: Path) -> int:
    """How many cells the mesh in `pm` has, as its own owner file says it (0 when it does not)."""
    f = Path(pm) / "owner"
    said = re.search(r"nCells:\s*(\d+)", f.open(errors="replace").read(4096)) if f.is_file() else None
    return int(said.group(1)) if said else 0


def zones(path: Path) -> list[tuple[str, int]]:
    """The zones of a cellZones, faceZones or pointZones file and how much each holds."""
    if not Path(path).is_file():
        return []
    return [(name, int(n)) for name, n in re.findall(
        r"([^\s(){}]+)\s*\{\s*type\s+\w+Zone;[^{}]*?(?:cell|face|point)Labels\s+List<label>\s*(\d+)", Path(path).read_text(errors="replace"))]


def whole_zones_again(pm: Path, names: list[str]) -> None:
    """The zones that held every cell of the mesh (`names`), on the mesh as it is now: they hold every cell of it again."""
    from meshpipeline.engines.bodyfit.hexcore_block import _HDR
    n = how_many(pm)
    if not names or not n:
        return
    cells = "\n".join(map(str, range(n)))
    (Path(pm) / "cellZones").write_text(
        _HDR.format(cls="regIOobject", extra='location "constant/polyMesh"; ', obj="cellZones") + f"{len(names)}\n(\n" + "".join(
            f"{z}\n{{\n    type cellZone;\ncellLabels      List<label> \n{n}\n(\n{cells}\n)\n;\n}}\n" for z in names) + ")\n")


def unfit(case: Path) -> str:
    """Why this mesh's cells cannot be changed in place ('' when they can)."""
    from meshpipeline.engines import cfd_exports as CE
    from meshpipeline.engines.bodyfit.hexcore_block import read_boundary
    case = Path(case)
    if CE.is_multi_region(case):
        return "it holds several regions, each a mesh of its own joined to the next face to face"
    pm = case / "constant" / "polyMesh"
    every = how_many(pm)
    for name in ("cellZones", "faceZones", "pointZones"):
        # (a zone with nothing in it holds no cell back: snappyHexMesh leaves one, frozenPoints, in every mesh; nor does one of
        # every cell of the mesh, as Netgen's: the new cells are of it too, `whole_zones_again`)
        held = sum(n for _z, n in zones(pm / name) if not (name == "cellZones" and n == every))
        if held:
            return f"it has {name} with {held:,} {name[:-5]}s in them, and cells put in anew belong to none of them"
    try:
        paired = [p["name"] for p in read_boundary(pm) if p["type"] in PAIRED]
    except (OSError, ValueError):
        return "its boundary file could not be read"
    return f"the faces of {', '.join(paired)} are paired by their order" if paired else ""


# ------------------------------------------------------------------------------------------------- which cells
def places_of(c: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The places of the spot: boxes and points with their radius, mm."""
    where = dict(c.get("where") or {})
    return list(where.get("places") or []) or ([where] if where.get("box") is not None or where.get("point") is not None else [])


def near(X: np.ndarray, places: list[dict[str, Any]], pad: float = 0.0) -> np.ndarray:
    """The points (mm) inside one of these places or within `pad` of it."""
    from scipy.spatial import cKDTree
    out = np.zeros(len(X), bool)
    balls = [(p["point"], float(p.get("radius_mm") or 0.0)) for p in places if p.get("point") is not None]
    if balls:
        at, r = np.array([p for p, _r in balls], float), np.array([q for _p, q in balls]) + pad
        close = np.flatnonzero(np.all((X >= (at - r[:, None]).min(axis=0)) & (X <= (at + r[:, None]).max(axis=0)), axis=1))
        if len(close):
            tree = cKDTree(X[close])
            for a in range(0, len(at), 256):
                for got in tree.query_ball_point(at[a:a + 256], r[a:a + 256] * (1 + 1e-12) + 1e-12):
                    out[close[got]] = True
    for p in places:
        if p.get("box") is not None:
            b = np.asarray(p["box"], float).reshape(2, 3)
            out |= np.all((X >= b.min(axis=0) - pad) & (X <= b.max(axis=0) + pad), axis=1)
    return out


def _middles(places: list[dict[str, Any]]) -> np.ndarray:
    return np.array([p["point"] if p.get("point") is not None else np.asarray(p["box"], float).reshape(2, 3).mean(axis=0)
                     for p in places], float).reshape(-1, 3)


def picked(m: dict, c: Mapping[str, Any], cc: np.ndarray) -> np.ndarray:
    """The cells of the spot: those whose middle is in one of its places (the nearest one where a place holds none), or
    near its faces."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines.bodyfit import local_rework as LR
    places = places_of(c)
    if not places:
        return LR.area_cells(m, dict(c.get("where") or {}), cc=cc, wall_points_mm=np.asarray(c["wall_points_mm"], float)
                             if c.get("wall_points_mm") else None, reach_mm=c.get("reach_mm"))
    out = near(cc * 1e3, places)
    out[cKDTree(cc * 1e3).query(_middles(places))[1]] = True
    return out


def with_room(m: dict, places: list[dict[str, Any]], room: float) -> np.ndarray:
    """The cells of these places with `room` of the longest edges they have round them, one bool a cell."""
    from scipy.spatial import cKDTree
    X = m["points"] * 1e3
    inside = near(X, places)
    inside[cKDTree(X).query(_middles(places), k=min(8, len(X)))[1].ravel()] = True
    mine = SP._cells_on(m, inside)
    f = np.flatnonzero(mine[m["owner"]])
    V, sz = m["verts"][SP._corners(m["start"][f], m["size"][f])], m["size"][f].astype(np.int64)
    ahead = np.arange(len(V)) + 1
    ahead[np.cumsum(sz) - 1] = np.cumsum(sz) - sz
    pad = room * float(np.linalg.norm(X[V[ahead]] - X[V], axis=1).max(initial=0.0))
    return mine | SP._cells_on(m, near(X, places, pad))


# ------------------------------------------------------------------------------------------------- there and back
def cells_of(m: dict, patches: list[dict]) -> SC.Cells:
    """The small mesh as the script's cells: its cut is no wall, and its nodes there stay."""
    ni = len(m["neighbour"])
    label = np.full(len(m["owner"]), -1, np.int64)
    names, fixed = {}, np.zeros(0, np.int64)
    for i, p in enumerate(patches):
        a, n = int(p["startFace"]), int(p["nFaces"])
        if p["name"] == SP.EDGE:
            fixed = np.unique(m["verts"][SP._corners(m["start"][a:a + n], m["size"][a:a + n])])
        else:
            label[a:a + n] = i
            names[i] = str(p["name"])
    return SC.Cells(P=m["points"] * 1e3, verts=np.asarray(m["verts"], np.int64), start=np.asarray(m["start"], np.int64),
                    size=np.asarray(m["size"], np.int64), owner=np.asarray(m["owner"], np.int64),
                    neighbour=np.append(np.asarray(m["neighbour"], np.int64), np.full(len(m["owner"]) - ni, -1)),
                    label=label, n=int(m["n_cells"]), names=names, fixed=np.asarray(fixed, np.int64))


def _wall(m: SC.Cells, scene: str | Path | None):
    """Two measures of wall faces: how far new ones are off the part or the wall there was, whichever is nearer them; and how
    far those of the wall there was are off the part (0 with no part to hold them against), which is how deep a dent goes."""
    from meshpipeline.cad.nearest_triangle import nearest
    old = np.flatnonzero(m.label >= 0)
    size = np.maximum(m.size[old] - 2, 0)
    of = np.repeat(np.arange(len(old)), size)
    k = np.arange(len(of)) - np.repeat(np.cumsum(size) - size, size) + 1
    at = m.start[old][of]
    tris = m.P[np.stack([m.verts[at], m.verts[at + k], m.verts[at + k + 1]], axis=1)]
    label = m.label[old][of]
    part = np.zeros((0, 3, 3))
    if scene and Path(scene).with_suffix(".npz").is_file():
        with np.load(Path(scene).with_suffix(".npz")) as z:
            part = np.asarray(z["X"], float)[z["T"]]
        lo, hi = m.P.min(axis=0), m.P.max(axis=0)
        part = part[np.all((part.max(axis=1) >= lo) & (part.min(axis=1) <= hi), axis=1)]

    def off(P: np.ndarray, faces: list[np.ndarray], labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n = np.array([len(f) + 1 for f in faces])
        X = np.concatenate([np.vstack([P[f], P[f].mean(axis=0)]) for f in faces])
        of_face = np.repeat(np.arange(len(faces)), n)
        mine = np.isin(label, labels)
        d, on = nearest(X, tris[mine])
        if len(part):
            d = np.minimum(d, nearest(X, part)[0])
        far = np.zeros(len(faces))
        np.maximum.at(far, of_face, d)
        return label[mine][on[np.cumsum(n) - 1]], far

    def dent(faces: list[np.ndarray]) -> float:
        return float(nearest(np.concatenate([np.vstack([m.P[f], m.P[f].mean(axis=0)]) for f in faces]), part)[0].max()) if len(part) else 0.0
    return off, dent


def put_together(m: dict, patches: list[dict], t: SC.Taken) -> dict:
    """The small mesh with the change in it, as local_rework.stitch_cells gives one: the kept cells in their order, then the
    new ones; `point_of_old` where each old point is (-1: no cell uses it, or it moved)."""
    own, nei = np.asarray(m["owner"], np.int64), np.asarray(m["neighbour"], np.int64)
    start, size, verts = (np.asarray(m[k], np.int64) for k in ("start", "size", "verts"))
    ni, n0 = len(nei), len(m["points"])
    keep = ~t.gone
    no, K = np.cumsum(keep) - 1, int(keep.sum())
    P = np.vstack([m["points"], t.P[n0:] * 1e-3])
    P[:n0][t.moved[:n0]] = t.P[:n0][t.moved[:n0]] * 1e-3
    both = np.flatnonzero(keep[own[:ni]] & keep[nei])
    new = np.concatenate([t.meets[:, 0], t.split[:, 0], t.inner[:, 0]]).astype(np.int64)
    kept_side = np.concatenate([no[t.meets[:, 1]], no[t.split[:, 1]]]).astype(np.int64)
    a, b = t.cell[t.inner[:, 0]], t.cell[t.inner[:, 1]]
    first = np.concatenate([np.zeros(len(kept_side), bool), a < b])          # (a face looks out of the lower cell)
    o = np.concatenate([no[own[both]], kept_side, K + np.minimum(a, b)])
    n = np.concatenate([no[nei[both]], K + t.cell[new[:len(kept_side)]], K + np.maximum(a, b)])
    v0, _s, z0 = SC._some(verts, start, size, both)
    v1, s1, z1 = SC._some(t.verts, t.start, t.size, new)
    V, Z = np.concatenate([v0, SC._turned(v1, s1, z1, ~first)]), np.concatenate([z0, z1])
    order = np.lexsort((n, o))
    parts = [SC._some(V, np.cumsum(Z) - Z, Z, order)]
    owner, rows, at = [o[order]], [], len(order)
    for i, p in enumerate(patches):
        f = int(p["startFace"]) + np.arange(int(p["nFaces"]))
        f = f[keep[own[f]]]
        w = t.wall[t.wall[:, 1] == i, 0]
        parts += [SC._some(verts, start, size, f), SC._some(t.verts, t.start, t.size, w)]
        owner += [no[own[f]], K + t.cell[w]]
        rows.append({**p, "startFace": at, "nFaces": len(f) + len(w)})
        at += len(f) + len(w)
    V, Z = np.concatenate([x[0] for x in parts]), np.concatenate([x[2] for x in parts])
    used = np.zeros(len(P), bool)
    used[V] = True
    to = np.where(used, np.cumsum(used) - 1, -1)
    return {"points": P[used], "verts": to[V], "start": np.cumsum(Z) - Z, "size": Z, "owner": np.concatenate(owner),
            "neighbour": n[order], "patches": rows, "n_cells": K + t.n_new, "kept_cells": K, "n_internal": len(order),
            "point_of_old": np.where(t.moved[:n0], -1, to[:n0])}


def _worst(no: np.ndarray, sk: np.ndarray, m: dict, cells: np.ndarray, limit: float) -> dict[str, Any]:
    """How bad the faces of these cells are."""
    from meshpipeline.engines.bodyfit import local_rework as LR
    f = LR._faces_of(m, cells)
    mine = np.append(f, len(m["neighbour"]) + np.flatnonzero(cells[m["owner"][len(m["neighbour"]):]]))
    return {"area_worst_non_ortho": round(float(no[f].max(initial=0.0)), 3), "area_faces_past_limit": int((no[f] > limit).sum()),
            "area_worst_skewness": round(float(sk[mine].max(initial=0.0)), 3)}


def _told(m: dict, c: Mapping[str, Any], area: np.ndarray, no: np.ndarray, sk: np.ndarray, vol: np.ndarray, limit: float) -> dict[str, Any]:
    """What the script reads of the spot: each of its cells' worst face and room, and the limits."""
    ni = len(m["neighbour"])
    worst_no, worst_sk = np.zeros(int(m["n_cells"])), np.zeros(int(m["n_cells"]))
    for side in (m["owner"][:ni], m["neighbour"]):
        np.maximum.at(worst_no, side, no)
        np.maximum.at(worst_sk, side, sk[:ni])
    np.maximum.at(worst_sk, m["owner"][ni:], sk[ni:])
    rows = np.flatnonzero(area)
    return {"non_ortho": worst_no[rows].round(2).tolist(), "skewness": worst_sk[rows].round(3).tolist(),
            "volume_mm3": [float(f"{v * 1e9:.4g}") for v in vol[rows]], "non_ortho_limit": limit,
            "at_mm": _middles(places_of(c)).round(4).tolist(), "part_to_mm": float((c.get("with") or {}).get("to_mm") or 1.0)}


def run_one(case: str | Path, c: Mapping[str, Any], *, limit_deg: float) -> dict[str, Any]:
    """The script of the rework `c` run on the mesh in `case`: the record local_rework.rework gives (area, before, after,
    outside, _made), with what it printed. Never raises; the mesh is written only when what it left fits. `_edge`: it took
    out a cell at the cut, and gets more room."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import band_mend as BM
    from meshpipeline.engines.bodyfit import local_rework as LR
    from meshpipeline.engines.bodyfit.hexcore_block import read_boundary
    t0, more = time.monotonic(), dict(c.get("with") or {})
    pm = Path(case) / "constant" / "polyMesh"
    rec: dict[str, Any] = {"rule": LR.RULE, "tool": TOOL, "where": dict(c.get("where") or {}), "ok": False, "changed": False}
    try:
        m = CM.read(case)
        if m is None:
            return {**rec, "crashed": True, "why": "the mesh could not be read"}
        patches = read_boundary(pm)
        vol, cc = CM.volumes_and_centres(m)
        area = picked(m, c, cc)
        if not area.any():
            return {**rec, "why": "no cell of the mesh is there"}
        no, sk = BM.face_non_ortho(m, m["points"], cc), CM.face_skewness(m, cc)
        S = cells_of(m, patches)
        got, printed = SC.run(str((c.get("args") or {}).get("code") or ""), S, area, _told(m, c, area, no, sk, vol, float(limit_deg)),
                              cad=more.get("cad") or "", cores=int(more.get("cores") or 1))
        rec["printed"] = printed
        cut = next((p for p in patches if p["name"] == SP.EDGE), None)
        if cut is not None:
            at_cut = np.zeros(S.n, bool)
            at_cut[m["owner"][int(cut["startFace"]):int(cut["startFace"]) + int(cut["nFaces"])]] = True
            if at_cut[np.asarray(got["gone"], np.int64)].any():
                return {**rec, "_edge": True, "why": "the script took out a cell at the edge of what it was given"}
        wall, dent = _wall(S, more.get("scene"))
        t = SC.taken(S, got, split=True, wall=wall, dent=dent)
        gone = t.gone
        lo, hi = (cc[gone].min(axis=0) * 1e3, cc[gone].max(axis=0) * 1e3) if gone.any() else (np.zeros(3), np.zeros(3))
        rec["area"] = {"cells_picked": int(area.sum()), "cells_redone": int(gone.sum()),
                       "box_mm": [round(float(x), 3) for x in (*lo, *hi)]}
        rec["before"] = {"cells": int(m["n_cells"]), **_worst(no, sk, m, gone | area, float(limit_deg)),
                         "worst_non_ortho": round(float(no.max(initial=0.0)), 3)}
        M = put_together(m, patches, t)
        mm = {**{k: M[k] for k in ("points", "verts", "start", "size", "owner", "neighbour", "n_cells")}}
        vol1, cc1 = CM.volumes_and_centres(mm)
        made = np.zeros(int(M["n_cells"]), bool)
        made[M["kept_cells"]:] = True
        if (vol1[made] <= 0).any():
            return {**rec, "why": f"{int((vol1[made] <= 0).sum())} of the new cells have no volume or are inside out"}
        no1, sk1 = BM.face_non_ortho(mm, mm["points"], cc1), CM.face_skewness(mm, cc1)
        stayed = np.append((area & ~gone)[~gone], np.zeros(t.n_new, bool))
        rec["after"] = {"cells": int(M["n_cells"]), "area_cells": int(made.sum()), **_worst(no1, sk1, mm, made | stayed, float(limit_deg)),
                        "worst_non_ortho": round(float(no1.max(initial=0.0)), 3)}
        rec["outside"] = LR.outside_same(m, gone, {**mm, "point_of_old": M["point_of_old"]}, vol, halved=t.split[:, 1])
        if rec["outside"]["cells_changed_outside"] or not rec["outside"]["kept_points_identical"]:
            return {**rec, "why": "a cell the script did not name changed: not written"}
        if t.off_mm is not None:
            rec["wall_off_the_part_mm"] = float(f"{t.off_mm:.3g}")
        if made.any():
            rec["views"] = LR.area_views(mm, made, no1, cc1)
        LR.write(pm, M)
        CM.let_go()
        went = np.flatnonzero(t.moved[:len(m["points"])])
        return {**rec, "ok": True, "changed": True, "how": "the script's cells", "_made": (gone, made),
                "_moved": (m["points"][went], t.P[went] * 1e-3)}
    except SC.NotTaken as why:
        return {**rec, "why": str(why), "looked": why.looked}
    except Exception as exc:  # noqa: BLE001 - a local fix is never fatal: the mesh stays as it was
        logger.warning("spot script: not applied", exc_info=True)
        return {**rec, "ok": False, "changed": False, "crashed": True, "why": f"{type(exc).__name__}: {str(exc)[:300]}", **LR.ran_out(exc)}
    finally:
        rec["seconds"] = round(time.monotonic() - t0, 2)
