# Responsibility: ONE PLACE CHANGED ON A FINISHED MIX, the rest of it kept: the thin parts' sheet and the solid parts' tetrahedra
#   are each kept as they were made, before they are joined; a mark changes the one it lies on (the sheet by
#   engines/shell_mark, the solid by engines/gmsh/fea_region_tools) and the two are joined again as at first.
# Owns: what a mix keeps for a later change (`keep`), which of the two a mark lies on (measured to the metal itself), and the
#   record of what was changed (shell_mark's own shape, so every reader of it is served).
# Boundaries: it joins and writes nothing (engines/body_treatment and engines/shell_run do, by their own rules) and never
#   meshes a part again. A mark that cannot be made leaves the mix there as it was, said. No model, no store.
# Collaborates with: engines/body_treatment.py (parts kept solid beside thin ones), engines/shell_run.py with
#   engines/mixed_run.py (one part whose thick regions are kept solid), engineer/routes/sheet_fea.py (writes the marks).
"""A PLACE ON A MIX (docs/RULES.md VER-shmark9)."""
from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines.mixed_mesh import SolidPart

logger = logging.getLogger(__name__)

#: the solid parts as made (their nodes in mm, the tetrahedra, each named face's nodes), beside shell_mark.KEPT_FILE
SOLID_FILE = "solid_as_made.npz"
#: the solid parts' own folder in it: their CAD in metres and in millimetres, and their mesh.msh
SOLID = "solid"
SHAPE = "region.brep"
#: how far apart two bodies may stand from a mark and both be at it, as a share of the wall there
AT_BOTH = 0.25


@dataclass
class Changed:
    """A finished mix with its marks made: the two meshes to join again, and what was done (shell_mark's rec["mark_change"])."""
    shell: Any
    solid: SolidPart
    solid_quality: dict[str, Any]
    quality: dict[str, Any]
    change: dict[str, Any] = field(default_factory=dict)


def keep(folder: Path, shell: Any, solid: SolidPart) -> None:
    """The two meshes of a mix kept in its work folder before they are joined."""
    from meshpipeline.engines import shell_mark as SM

    SM.keep(folder, shell)
    np.savez_compressed(folder / SOLID_FILE, xyz=solid.xyz, tets=solid.tets, names=np.asarray(list(solid.faces), dtype=str),
                        **{f"face_{i}": np.asarray(v, dtype=np.int64) for i, v in enumerate(solid.faces.values())})


def solid_of(folder: Path) -> SolidPart:
    with np.load(folder / SOLID_FILE, allow_pickle=False) as z:
        return SolidPart(xyz=z["xyz"], tets=z["tets"], faces={str(n): z[f"face_{i}"] for i, n in enumerate(z["names"].tolist())})


def ready(folder: Path) -> bool:
    """Whether a mix's work folder holds what a change starts from."""
    from meshpipeline.engines import shell_mark as SM

    return all((folder / f).is_file() for f in (SM.KEPT_FILE, SOLID_FILE)) and (folder / SOLID / "mesh.msh").is_file()


def base_of(ws: Path, folder: str) -> tuple[dict[str, Any], Path] | None:
    """(the marks sent, the finished mix's work folder) when this run changes a mix that can be changed; else None."""
    from meshpipeline.engines import shell_mark as SM

    marks = SM.marks_in(ws)
    parent = SM.parent_dir(ws, str(marks.get("job") or "")) if marks else None
    return (marks, parent / folder) if marks and parent is not None and ready(parent / folder) else None


# ------------------------------------------------------------------------------------------------- the solid parts
def _index(ids: np.ndarray, of: np.ndarray) -> np.ndarray:
    order = np.argsort(ids)
    return order[np.searchsorted(ids, of, sorter=order)]


def names_of(mesh: Any, solid: SolidPart) -> dict[int, str]:
    """Each CAD face's number in the solid parts' own mesh -> the name the mix gave it: the named face all its nodes are on."""
    from scipy.spatial import cKDTree

    xyz = np.asarray(mesh.xyz, dtype=float) * 1000.0
    _d, near = cKDTree(solid.xyz).query(xyz)
    ids = np.asarray(mesh.node_ids)
    sets = sorted(((name, set(np.asarray(v).tolist())) for name, v in solid.faces.items()), key=lambda x: len(x[1]))
    out: dict[int, str] = {}
    for tag, tri in mesh.faces.items():
        on = set((near[_index(ids, np.unique(tri))] + 1).tolist())
        if name := next((n for n, s in sets if on <= s), None):
            out[int(tag)] = name
    return out


def solid_part(mesh: Any, names: Mapping[int, str]) -> SolidPart:
    """A solid FEA mesh (metres) as a mix's solid parts (mm, nodes 1..n), its faces by their names."""
    ids = np.asarray(mesh.node_ids)
    tets = _index(ids, np.asarray(mesh.elements)) + 1
    mid = {}
    for row in tets.tolist() if tets.shape[1] == 10 else []:
        for m, (a, b) in zip(row[4:], ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)), strict=True):
            mid[(min(row[a], row[b]), max(row[a], row[b]))] = m
    faces: dict[str, set[int]] = {}
    for tag, tri in mesh.faces.items():
        on = faces.setdefault(names.get(int(tag), f"Face_{tag}"), set())
        for t in (_index(ids, np.asarray(tri)) + 1).tolist():
            on |= {*t, *(m for a, b in zip(t, [*t[1:], t[0]], strict=True) if (m := mid.get((min(a, b), max(a, b)))))}
    return SolidPart(xyz=np.asarray(mesh.xyz, dtype=float) * 1000.0, tets=tets,
                     faces={n: np.asarray(sorted(v), dtype=np.int64) for n, v in faces.items()})


def _on_solid(mesh: Any, cad: Any, m: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    """One mark made on the solid parts' mesh by their own local tools: (the mesh, what was done)."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines import shell_mark as SM
    from meshpipeline.engines.gmsh import fea_region_tools as RT

    ask, kind = m.get("ask") or {}, str((m.get("ask") or {}).get("kind") or "")
    X, ids = np.asarray(mesh.xyz, dtype=float), np.asarray(mesh.node_ids)
    info: dict[str, Any] = {"ordinal": m.get("ordinal"), "kind": kind, "where": "solid", "ok": True, "on": "solid"}
    if m.get("on_tris"):
        tags = np.concatenate([np.full(len(t), k) for k, t in mesh.faces.items()])
        tris = np.vstack([np.asarray(t) for t in mesh.faces.values()])
        _d, at = cKDTree(X[_index(ids, tris)].mean(axis=1)).query(np.asarray(m["on_tris"], dtype=float).mean(axis=1) / 1000.0)
        hit, n = np.unique(tags[at], return_counts=True)
        core = RT.region_from_faces(mesh, hit[n >= SM.FACE_SHARE * n.max()].tolist(), layers=1)
    else:
        P = X[_index(ids, np.asarray(mesh.elements)[:, :4])]
        c = np.asarray(m["center_m"], dtype=float)
        d = np.linalg.norm(P.mean(axis=1) - c, axis=1)
        here = float(np.median(np.linalg.norm(P[int(np.argmin(d))][[0, 1, 2]] - P[int(np.argmin(d))][[1, 2, 0]], axis=1)))
        core = RT.region_from_ball(mesh, c, max(float(m.get("radius_m") or 0.0), float(d.min()) + 0.5 * here))
    if kind == "script":
        return mesh, {**info, "kept": True, "unchanged": True, "note": SM.KEPT_WORDS,
                      "why": "the place is on a solid part of this mix, and there a script does not run on the finished mesh"}
    if kind == "quality":
        res = RT.apply_tool(mesh, cad, "improve_quality", {"region": core})
    else:
        size, share = (float(ask["size_mm"]), None) if kind == "size" else (None, SM.step_of(ask))
        res = RT.apply_tool(mesh, cad, "remesh_size", {"region": core, **({"size_mm": size, "typed": True} if size else
                                                                          {"factor": share})})
        info["size_mm"] = size
    if not res.ok:
        return mesh, {**info, "kept": True, "unchanged": True, "note": SM.KEPT_WORDS, "why": res.note}
    there = res.measured.get("size_mm") or [None, None]
    return res.mesh, {**info, "note": res.note, "laid": "free", "measured_mm": there[0], "there_mm": list(there),
                      "made": list(res.measured.get("elements") or [])}


# ------------------------------------------------------------------------------------------------- the change
def _split_marks(marks: Sequence[Mapping[str, Any]], shell: Any, cad: Any, shape: Path) -> tuple[list, list]:
    """(the marks on the sheet, those on the solid parts): by whose metal stands nearest the place, both where they meet there."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt
    from OCP.TopoDS import TopoDS_Shape

    from meshpipeline.engines import shell_mark as SM

    solid = TopoDS_Shape()
    BRepTools.Read_s(solid, str(shape), BRep_Builder())
    C = SM.centres(shell)
    thin, thick = [], []
    for m in marks:
        P = np.asarray(m["on_tris"], dtype=float).mean(axis=1) if m.get("on_tris") else \
            np.asarray(m["center_m"], dtype=float).reshape(1, 3) * 1000.0
        wall = np.asarray([float(shell.wall[int(np.argmin(np.linalg.norm(C - p, axis=1)))]) for p in P])
        to_sheet = np.maximum(np.linalg.norm(np.asarray(cad.project(P)).reshape(-1, 3) - P, axis=1) - wall / 2.0, 0.0)
        to_solid = np.asarray([BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, p))).Vertex(), solid).Value()
                               for p in P])
        gap = float(np.median(to_sheet - to_solid))
        both = AT_BOTH * float(np.median(wall))
        if gap <= both:
            thin.append(m)
        if gap >= -both:
            thick.append(m)
    return thin, thick


def _once(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One row a mark: where it was on both, the one that was changed, the other's reason with it."""
    out: dict[Any, dict[str, Any]] = {}
    for r in rows:
        had = out.get(r.get("ordinal"))
        a, b = (r, had) if had is None or had.get("kept") else (had, r)
        out[r.get("ordinal")] = dict(a) if b is None else {**a, "beside": str(b.get("why") or b.get("note") or "")}
    return list(out.values())


def changed(marks: Mapping[str, Any], base: Path, out: Path, *, surface: str, record: Mapping[str, Any]) -> Changed:
    """The finished mix whose work folder is `base` with its marks made, its own copy left in `out` for the next change.
    `surface`: the mid-surface file of its sheet; `record`: the walls as read for it."""
    from meshpipeline.engines import shell_mark as SM
    from meshpipeline.engines.gmsh import fea_region_tools as RT
    from meshpipeline.engines.gmsh import shell_region_tools as ST

    if out.resolve() != base.resolve():
        shutil.copytree(base, out, dirs_exist_ok=True)
    shell, solid = SM.kept(base), solid_of(base)
    cad = ST.MidSurface(base / surface)
    thin, thick = _split_marks(marks["marks"], shell, cad, base / SOLID / SHAPE)
    new, region = shell, []
    info: dict[str, Any] = {"marks": []}
    if thin:
        new, info = SM.local(shell, cad, {"marks": thin}, record)
        region = list(info["region"])
    rec: dict[str, Any] = {}
    SM.finish(rec, {"change": {"marks": thin}, "parent": shell, "mesh": new, "cad": cad,
                    "local": {"marks": info["marks"], "region": region}}, new, None)
    change = rec["mark_change"]
    change.setdefault("marks_done", [])
    figures = json.loads((base / SOLID / "quality.json").read_text(encoding="utf-8")) if (base / SOLID / "quality.json").is_file() else {}
    n0 = len(solid.tets)
    if thick:
        mesh, scad = RT.load_run(base / SOLID)
        names, was = names_of(mesh, solid), mesh
        for m in thick:
            mesh, info = _on_solid(mesh, scad, m)
            change["marks_done"].append(info)
        if mesh is not was:
            solid = solid_part(mesh, names)
            RT.write_msh(mesh, scad, out / SOLID / "mesh.msh")
            keys = {tuple(r) for r in np.sort(np.asarray(was.elements)[:, :4], axis=1).tolist()}
            stood = sum(tuple(r) in keys for r in np.sort(np.asarray(mesh.elements)[:, :4], axis=1).tolist())
            change["changed"] = [change["changed"][0] + n0 - stood, change["changed"][1] + len(solid.tets) - stood]
            figures = {**figures, "elements": int(len(solid.tets))}
    change["marks_done"] = _once(change["marks_done"])
    if all(d.get("kept") for d in change["marks_done"]):
        raise ValueError("; ".join(dict.fromkeys(str(d.get("why") or d.get("note")) for d in change["marks_done"])))
    change["elements"] = [int(shell.n_elements) + n0, int(new.n_elements) + len(solid.tets)]
    keep(out, new, solid)
    return Changed(shell=new, solid=solid, solid_quality=figures, quality={}, change=change)


__all__ = ["Changed", "SHAPE", "SOLID", "SOLID_FILE", "base_of", "changed", "keep", "names_of", "ready", "solid_of", "solid_part"]
