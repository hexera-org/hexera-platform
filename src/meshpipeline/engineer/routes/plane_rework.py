# Responsibility: ONE PLACE CHANGED ON A FINISHED 2D FEA MESH (VER-shmark10), the rest of it the same to the last digit: the section's mesh kept as it was made, the place changed by the sheet's own tools (engines/shell_mark), and the finished model put back on the part's section.
# Boundaries: no meshing of the whole section and no words read; a place that cannot be changed stays as it was, said. Lengths are mm. Nothing is written but the kept mesh; the build writes its files (engineer/routes/plane_fea).
# Collaborates with: engineer/routes/plane_fea.py (hands over a build with a rework), engineer/routes/sheet_fea.py (reads a rework, tells a change), engines/shell_mark.py (makes the change), engines/gmsh/shell_region_tools.py (its CAD).
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

#: the section's mesh as made, beside the build's files
KEPT_FILE = "section_as_made.npz"
#: gmsh's element types: (corners, order) -> its number; a line's by order; a point's
_TYPE = {(3, 1): 2, (4, 1): 3, (3, 2): 9, (4, 2): 16}
_LINE, _POINT = {1: 1, 2: 8}, 15
#: a node is on the section's outline within this share of the mesh's own size there
ON_LINE = 0.25


class NotReworked(RuntimeError):
    """The rework cannot be made on that build; why, in words."""


# KEPT ------------------------------------------------------------------------------------------------------------

def keep(folder: Path, mesh: Mapping[str, Any]) -> None:
    more = {f"{k}{b['corners']}": b[k] for b in mesh["blocks"] for k in ("full", "face")}
    np.savez_compressed(folder / KEPT_FILE, X=mesh["X"], edge_ids=np.asarray(list(mesh["edges"]), np.int64),
                        **{f"edge_{e}": seg for e, seg in mesh["edges"].items()}, **more)


def kept(folder: Path) -> dict[str, Any] | None:
    path = folder / KEPT_FILE
    if not path.is_file():
        return None
    with np.load(path, allow_pickle=False) as z:
        return {"X": z["X"], "edges": {int(e): z[f"edge_{e}"] for e in z["edge_ids"].tolist()},
                "blocks": [{"corners": c, "full": z[f"full{c}"], "conn": z[f"full{c}"][:, :c], "face": z[f"face{c}"]}
                           for c in (4, 3) if f"full{c}" in z.files]}


# THE SECTION AS A FLAT SHEET ---------------------------------------------------------------------------------------

def as_sheet(mesh: Mapping[str, Any], parts: Mapping[int, int], wall_mm: float | None) -> Any:
    from meshpipeline.engines.shell_mesh import ShellMesh
    by = {b["corners"]: b for b in mesh["blocks"]}
    face = np.concatenate([by[c]["face"] for c in (4, 3) if c in by]).tolist()
    return ShellMesh(xyz=mesh["X"], quads=by[4]["conn"] if 4 in by else np.zeros((0, 4), np.int64),
                     trias=by[3]["conn"] if 3 in by else np.zeros((0, 3), np.int64), wall=np.full(len(face), wall_mm or 1.0),
                     mid=[f"F{f}" for f in face], part=[f"P{parts.get(f, 0)}" for f in face])


def _cad(gmsh: Any, faces: list[int]) -> Any:
    """The section's faces as the sheet's tools ask a CAD (shell_region_tools.MidSurface), in the model already open."""
    from meshpipeline.engines.gmsh.shell_region_tools import MidSurface

    class Section(MidSurface):
        def __init__(self) -> None:
            self._gmsh, self.model, self.faces = gmsh, gmsh.model.getCurrent(), list(faces)
            self.box = {t: np.asarray(gmsh.model.getBoundingBox(2, t), dtype=float) for t in faces}
    return Section()


def _keys(X: np.ndarray) -> list[tuple[float, ...]]:
    return [tuple(p) for p in np.asarray(X, float).tolist()]


def back(gmsh: Any, new: Any, old: Mapping[str, Any], order: int, edges_of: Callable[[list[int]], set[int]]) -> dict[str, Any]:
    """The changed sheet as the section's mesh again: every node, side and middle node that stood is the one it was; a new
    side on the section's outline lies on the CAD's own curve."""
    X0, model = old["X"], gmsh.model
    was = {k: i for i, k in enumerate(_keys(X0))}
    pts: list[np.ndarray] = list(X0)
    row = []
    for k, p in zip(_keys(new.xyz), new.xyz, strict=True):
        i = was.get(k)
        if i is None:
            i = was[k] = len(pts)
            pts.append(np.asarray(p, float))
        row.append(i)
    at = np.asarray(row, np.int64)
    mid: dict[tuple[int, int], int] = {}
    on: dict[tuple[int, int], int] = {}
    key = _pair
    for b in old["blocks"] if order == 2 else []:
        c = b["corners"]
        for r in b["full"].tolist():
            mid.update({key(r[i], r[(i + 1) % c]): r[c + i] for i in range(c)})
    for e, seg in old["edges"].items():
        on.update({key(int(a), int(b)): e for a, b in seg[:, :2].tolist()})
    blocks = []
    face_of = [int(m[1:]) for m in new.mid]
    nq = len(new.quads)
    for c, conn, face in ((4, at[new.quads], face_of[:nq]), (3, at[new.trias], face_of[nq:])):
        if len(conn):
            blocks.append({"corners": c, "conn": conn, "face": np.asarray(face, np.int64)})
    # (the outline: a side of one element, or between two faces)
    users: dict[tuple[int, int], list[int]] = {}
    for b in blocks:
        for r, f in zip(b["conn"].tolist(), b["face"].tolist(), strict=True):
            for i in range(b["corners"]):
                users.setdefault(key(r[i], r[(i + 1) % b["corners"]]), []).append(f)
    outline = {k for k, fs in users.items() if len(fs) == 1 or len(set(fs)) > 1}
    n0 = len(X0)
    for k in sorted(outline - on.keys()):
        a, b_ = k
        long = float(np.linalg.norm(pts[a] - pts[b_]))
        far: dict[int, float] = {}
        for e in edges_of(sorted(set(users[k]))):
            q = np.asarray(model.getClosestPoint(1, e, np.r_[pts[a], pts[b_]].tolist())[0], float).reshape(2, 3)
            far[e] = float(np.linalg.norm(q - np.asarray([pts[a], pts[b_]]), axis=1).max())
        e = min(far, key=lambda x: far[x])
        if far[e] > ON_LINE * long:
            raise NotReworked("the mesh there would leave the section's outline")
        on[k] = e
        for v in k:
            if v >= n0:
                pts[v] = np.asarray(model.getClosestPoint(1, e, pts[v].tolist())[0], float)
    for b in blocks:
        full = b["conn"]
        if order == 2:
            rows = []
            for r in b["conn"].tolist():
                ms = []
                for i in range(b["corners"]):
                    k = key(r[i], r[(i + 1) % b["corners"]])
                    if k not in mid:
                        p = 0.5 * (pts[k[0]] + pts[k[1]])
                        if k in outline:
                            p = np.asarray(model.getClosestPoint(1, on[k], p.tolist())[0], float)
                        mid[k] = len(pts)
                        pts.append(p)
                    ms.append(mid[k])
                rows.append([*r, *ms])
            full = np.asarray(rows, np.int64)
        b["full"] = full
    edges: dict[int, list[list[int]]] = {}
    for k in sorted(outline):
        edges.setdefault(on[k], []).append([*k, *([mid[k]] if order == 2 else [])])
    return {"X": np.asarray(pts, float), "blocks": blocks, "edges": {e: np.asarray(s, np.int64) for e, s in edges.items()}}


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def straight(mesh: Mapping[str, Any]) -> dict[str, Any]:
    """The mesh by its elements' corners alone, as it was before their sides were laid on the CAD."""
    return {"X": mesh["X"], "edges": {e: s[:, :2] for e, s in mesh["edges"].items()},
            "blocks": [{**b, "full": b["conn"]} for b in mesh["blocks"]]}


def into_model(gmsh: Any, mesh: Mapping[str, Any], order: int) -> None:
    """The section's mesh put on its CAD in gmsh's model, as the mesher itself leaves one: measured and written the same way."""
    model, X = gmsh.model, mesh["X"]
    model.mesh.clear()
    put = np.zeros(len(X), bool)

    def add(dim: int, tag: int, rows: np.ndarray) -> None:
        mine = np.unique(rows)
        mine = mine[~put[mine]]
        put[mine] = True
        if len(mine):
            model.mesh.addNodes(dim, tag, (mine + 1).tolist(), X[mine].ravel().tolist())
    ends = {t for e in mesh["edges"] for _d, t in model.getBoundary([(1, e)], combined=False, oriented=False)}
    outline = np.unique(np.concatenate([s.ravel() for s in mesh["edges"].values()]))
    for t in sorted(ends):
        p = np.asarray(model.getValue(0, t, []), float)
        i = int(outline[int(np.argmin(np.linalg.norm(X[outline] - p, axis=1)))])
        add(0, t, np.asarray([i]))
        model.mesh.addElementsByType(t, _POINT, [], [i + 1])
    for e, seg in mesh["edges"].items():
        add(1, e, seg)
        model.mesh.addElementsByType(e, _LINE[order], [], (seg + 1).ravel().tolist())
    for b in mesh["blocks"]:
        for f in np.unique(b["face"]).tolist():
            rows = b["full"][b["face"] == f]
            add(2, f, rows)
            model.mesh.addElementsByType(f, _TYPE[(b["corners"], order)], [], (rows + 1).ravel().tolist())


# THE REWORK --------------------------------------------------------------------------------------------------------

def base_of(out: Path, controls: list[dict[str, Any]], folder: str) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """(the base's name, its section's mesh, its commands' rows) for the reworks set, or NotReworked."""
    from meshpipeline.engineer.routes.gmsh_fea import _plain
    base = str([c for c in controls if c.get("op") == "rework"][-1].get("base") or "")
    bdir = out.parent / base
    try:
        was = json.loads((bdir / "job.json").read_text(encoding="utf-8")).get("controls") or []
        rows = json.loads((bdir / "result.json").read_text(encoding="utf-8")).get("applied") or []
    except (OSError, ValueError):
        raise NotReworked(f"there is no mesh {base} to rework") from None
    if _plain(was) != _plain(controls):
        raise NotReworked(f"the commands changed since {base} (a rework keeps every other command as it was)")
    mesh = kept(bdir / folder)
    if mesh is None:
        raise NotReworked(f"{base} was made before one place of a 2D mesh could be changed: build it again, then change the place")
    return base, mesh, rows


def changed(gmsh: Any, base: str, old: Mapping[str, Any], sec: Mapping[str, Any], controls: list[dict[str, Any]], order: int, wall_mm: float | None,
            surface: tuple[np.ndarray, np.ndarray, np.ndarray], edges_of: Callable[[list[int]], set[int]],
            bad: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the section's mesh with every rework on `base` made, a row for each). `surface`: the scene's (points mm, triangles,
    the face of each); `bad`: the base's elements past the shape limit, as places. NotReworked when none can be read."""
    bad = bad or []
    from meshpipeline.engineer.routes import sheet_fea as SH
    from meshpipeline.engines import shell_mark as SM
    X, T, F = surface

    def tris(fids: list[str]) -> list | None:
        sel = T[np.isin(F, [int(f[1:]) for f in fids])]
        return X[sel].tolist() if len(sel) else None
    names: dict[str, str | None] = {f"F{int(f)}": f"F{int(f)}" if int(f) in sec["faces"] else None for f in np.unique(F)}
    reworks = [c for c in controls if c.get("op") == "rework"]
    rows: list[dict[str, Any]] = []
    marks: list[dict[str, Any]] = []
    row_of: dict[int, dict[str, Any]] = {}
    for c in reworks:
        row = {"id": c.get("id"), "op": "rework", "done": False, "note": ""}
        rows.append(row)
        if str(c.get("base")) != base:
            row["note"] = f"it is on {c.get('base')}, not {base} (one base a build)"
            continue
        where = c.get("where") or {}
        at = [dict(p) for p in where.get("places") or []] or ([dict(p) for p in bad] if where.get("bad") else [where])
        if not at:
            row["note"] = f"{base} has no element past the shape limit, and no place was named"
        for w in at:
            got = SH.mark_at(len(marks) + 1, {**c, "where": w}, "a 2D model", tris, names)
            if isinstance(got, str):
                row["note"] = got
            else:
                marks.append(got)
                row_of[len(marks)] = row
    if not marks:
        raise NotReworked("; ".join(dict.fromkeys(r["note"] for r in rows)))
    sheet = as_sheet(old, sec["parts"], wall_mm)
    cad = _cad(gmsh, sec["faces"])
    change = {"job": base, "marks": marks}
    new, info = SM.local(sheet, cad, change, {"mids": [{"id": v, "faces": [v]} for v in names.values() if v]})
    if new is None:
        raise NotReworked(str(info.get("why") or "the place could not be changed").replace(", so the whole part was meshed again", ""))
    rec: dict[str, Any] = {}
    SM.finish(rec, {"change": change, "parent": sheet, "mesh": new, "local": info, "cad": cad}, new, None)
    said = rec.get("mark_change") or {}
    done = {int(d.get("ordinal") or 0): d for d in said.get("marks_done") or []}
    total, gone = (said.get("elements") or [sheet.n_elements])[0], (said.get("changed") or [0])[0]
    for r in rows:
        told = [SH.told_there(done[k]) for k, mine in row_of.items() if mine is r and k in done]
        if told:
            r["done"] = any(ok for ok, _w in told)
            said_ = [w for ok, w in told if ok == r["done"]]
            r["note"] = "; ".join(dict.fromkeys(said_)) + (f" ({len(said_)} of {len(told)} places)" if len(told) > 1 else "")
            off = any(SH.off_the_size(done[k]) for k, mine in row_of.items() if mine is r and k in done)
            if r["done"] or off:
                r["note"] += SH.untouched(total, gone, base)
            if off:
                r.update({"done": False, SH.CHANGED: True})
    gmsh.model.setCurrent(cad.model)
    return back(gmsh, new, old, order, edges_of), rows


__all__ = ["KEPT_FILE", "NotReworked", "as_sheet", "back", "base_of", "changed", "into_model", "keep", "kept", "straight"]
