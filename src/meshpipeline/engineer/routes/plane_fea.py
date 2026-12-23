# Responsibility: THE FEA ROUTE'S 2D BUILD: a part set to plane stress or plane strain (engineer/mesh_as) meshed flat, on its own section - the flat face the part is an extrusion of, or the flat surface a file draws - with the sizes, elements and named groups Opus set, written for the solvers with plane elements, and measured in the engineer's own facts.
# Boundaries: one child process per build (python -m meshpipeline.engineer.routes.plane_fea job.json), stopped only when it stalls; it reads the commands and the scene, never the user's words. A part that is not one section thick is refused with what was measured. Lengths are mm inside, metres in the files.
# Collaborates with: engineer/routes/gmsh_fea.py (hands the build here), engineer/routes/sheet_fea.py (the shape and growth figures of flat elements), engineer/gmsh_facts.py, engineer/gmsh_sizes.py, engines/fea_engineer.py (the delivery).
from __future__ import annotations

import json
import logging
import math
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import mesh_as as MA
from meshpipeline.engines import cell_size as CS

logger = logging.getLogger(__name__)
MODULE = "meshpipeline.engineer.routes.plane_fea"
#: the build's own folder, beside its facts
WORK = "plane"
DECK, MSH, RECORD = "mesh.inp", "mesh.msh", "plane.json"
#: two flat faces lie in one plane, and a wall stands square to it, within this share of the part's size / this cosine
SAME_PLANE, SQUARE = 1e-4, 1e-3
#: how far a part's volume may be from its section times its thickness before it is not an extrusion of it
EXTRUDED = 0.01
#: elements round a full circle when Opus sets none (the shape of a curved edge in quadratic elements)
PER_CIRCLE = 24
#: (corners, order) -> the solver element's number of nodes, gmsh's incomplete quads included
NODES = {(3, 1): 3, (4, 1): 4, (3, 2): 6, (4, 2): 8}


class NotFlat(RuntimeError):
    """The part has no one section a 2D model can stand for."""


def _normal(gmsh, face: int) -> np.ndarray | None:
    """The normal of a flat face, None for one that is not: measured over the face, since a scaled part's planes come back
    from the CAD kernel as splines."""
    lo, hi = gmsh.model.getParametrizationBounds(2, face)
    u, v = np.meshgrid(np.linspace(lo[0], hi[0], 7), np.linspace(lo[1], hi[1], 7))
    n = np.array(gmsh.model.getNormal(face, np.c_[u.ravel(), v.ravel()].ravel().tolist()), float).reshape(-1, 3)
    size = np.linalg.norm(n, axis=1)
    n = n[size > 0] / size[size > 0][:, None]
    return n[0] if len(n) and float((n @ n[0]).min()) > 1 - 1e-9 else None


def section(gmsh, diag: float, leave_out: set[int]) -> dict[str, Any]:
    """{"faces": the flat faces in one plane the model stands on, "parts": {face: part}, "normal", "origin",
    "thickness_mm" (None for a surface file)}. NotFlat when the part is not an extrusion of them."""
    occ, model = gmsh.model.occ, gmsh.model
    vols = [t for _d, t in model.getEntities(3) if t not in leave_out]
    flat = {t: m for _d, t in model.getEntities(2) if (m := _normal(gmsh, t)) is not None}
    if not flat:
        raise NotFlat("the part has no flat face, so it has no section a 2D model can stand for")
    main = max(flat, key=lambda t: occ.getMass(2, t))
    n, at = flat[main], np.array(occ.getCenterOfMass(2, main), float)
    level = [t for t, m in flat.items() if abs(abs(float(m @ n)) - 1) < SQUARE
             and abs(float((np.array(occ.getCenterOfMass(2, t), float) - at) @ n)) < SAME_PLANE * diag]
    if not vols:
        others = [t for _d, t in model.getEntities(2) if t not in level]
        if others:
            raise NotFlat(f"{len(others)} of the file's faces are not in one plane: a 2D model needs one flat section")
        return {"faces": sorted(level), "parts": dict.fromkeys(level, 0), "normal": n, "origin": at, "thickness_mm": None}
    parts: dict[int, int] = {}
    thick = []
    for v in vols:
        mine = [t for _d, t in model.getBoundary([(3, v)], oriented=False) if t in level]
        if not mine:
            raise NotFlat(f"P{v} does not reach the plane of the others' flat faces, so they have no one section")
        area, volume = sum(occ.getMass(2, t) for t in mine), occ.getMass(3, v)
        b = np.array(model.getBoundingBox(3, v), float)
        corners = np.array([[b[i], b[j], b[k]] for i in (0, 3) for j in (1, 4) for k in (2, 5)])
        deep = float(np.ptp(corners @ n)) if max(abs(n)) > 1 - SQUARE else volume / area
        if abs(area * deep - volume) > EXTRUDED * volume:
            raise NotFlat(f"P{v} is not one section thick: its largest flat face is {area:.4g} mm2 and it is {deep:.4g} mm "
                          f"deep there, {area * deep:.4g} mm3, but it holds {volume:.4g} mm3. A 2D model stands only for a "
                          "part that is one section pulled straight")
        thick.append(deep)
        parts |= dict.fromkeys(mine, v)
    if max(thick) - min(thick) > EXTRUDED * max(thick):
        raise NotFlat(f"the parts are {min(thick):.4g} to {max(thick):.4g} mm deep: one 2D model has one thickness")
    return {"faces": sorted(parts), "parts": parts, "normal": n, "origin": at, "thickness_mm": float(np.mean(thick))}


def _edges_of(gmsh, faces: list[int]) -> set[int]:
    return {t for _d, t in gmsh.model.getBoundary([(2, f) for f in faces], combined=False, oriented=False)}


class Sizes:
    """The size field on the section from the commands, and a row for each."""

    def __init__(self, gmsh, controls: list[dict[str, Any]], edges: set[int], faces: list[int], parts: Mapping[int, int],
                 diag: float):
        from meshpipeline.engineer import gmsh_sizes as GS
        self.gmsh, self.edges, self.faces, self.parts = gmsh, edges, faces, parts
        self.f = gmsh.model.mesh.field
        self.rows: list[dict[str, Any]] = []
        self.base = float(GS.unset_base_mm(diag))
        self.growth = next((float(c["rate"]) for c in reversed(controls) if c.get("op") == "growth"), GS.DEFAULT_GROWTH)
        for c in controls:
            if c.get("op") == "size" and c.get("where") == ["all"]:
                self.base = float(c["size_mm"])
        self.fields: list[int] = []
        self.coarser: list[int] = []            # sizes asked by name coarser than the rest of the part
        self.named: set[int] = set()            # the section's edges sized by name: no rule of our own goes finer there
        around = next((c for c in reversed(controls) if c.get("op") == "auto_refinement"), {})
        for c in controls:
            if c.get("op") == "size":
                self._size(c)
            elif c.get("op") == "graded_size":
                self._graded(c)
            elif c.get("op") == "growth":
                self.say(c, True, f"sizes grow at most {self.growth:g}x from one element to the next")
            elif c.get("op") == "auto_refinement":
                self.say(c, True, "curved edges sized by the elements round a circle" if around.get("on", True) else
                         "curved edges keep the size set")
        if around.get("on", True):
            self._curves(int(around.get("points_per_circle") or PER_CIRCLE))

    def say(self, c: Mapping[str, Any], done: bool, note: str) -> None:
        self.rows.append({"id": c.get("id"), "op": c.get("op"), "done": done, "note": note})

    def on_section(self, ref: str) -> list[int]:
        """The section's edges a face or edge of the part shows on it (a hole's wall is its rim)."""
        if ref.startswith("E") and ref[1:].isdigit():
            return [int(ref[1:])] if int(ref[1:]) in self.edges else []
        if ref.startswith("F") and ref[1:].isdigit() and int(ref[1:]) not in self.faces:
            return sorted(_edges_of(self.gmsh, [int(ref[1:])]) & self.edges)
        return []

    def _reach(self, small: float) -> float:
        return max((self.base - small) / max(self.growth - 1.0, 0.05), 0.0)

    def _near(self, edges: list[int], small: float, far: float | None = None, over: float | None = None) -> None:
        d = self.f.add("Distance")
        self.f.setNumbers(d, "CurvesList", edges)
        longest = max(self.gmsh.model.occ.getMass(1, e) for e in edges)
        self.f.setNumber(d, "Sampling", min(max(int(3 * longest / small), 20), 4000))
        t = self.f.add("Threshold")
        for k, v in (("InField", d), ("SizeMin", small), ("SizeMax", over or self.base), ("DistMin", 0.0),
                     ("DistMax", far if far is not None else self._reach(small))):
            self.f.setNumber(t, k, v)
        self.fields.append(t)

    def _curves(self, per_circle: int) -> None:
        by: dict[float, list[int]] = {}
        for e in self.edges - self.named:
            lo, hi = self.gmsh.model.getParametrizationBounds(1, e)
            k = max(self.gmsh.model.getCurvature(1, e, np.linspace(lo[0], hi[0], 9).tolist()), default=0.0)
            size = 2 * math.pi / (k * per_circle) if k > 1e-12 else self.base
            if size < self.base:
                by.setdefault(float(f"{size:.3g}"), []).append(e)
        for size, edges in by.items():
            self._near(edges, size)

    def _size(self, c: dict[str, Any]) -> None:
        from meshpipeline.engineer import gmsh_sizes as GS
        mm, off, on = float(c["size_mm"]), [], 0
        for ref in c.get("where") or []:
            if ref == "all":
                on += 1
            elif isinstance(ref, dict):
                self.fields.append(GS.region_field(self.f, ref, mm, self.base, self._reach(mm)))
                on += 1
            elif edges := self.on_section(str(ref)):
                self.named.update(edges)
                if mm < self.base:
                    self._near(edges, mm)
                else:
                    self.coarser.append(self._held("CurvesList", edges, mm, 0.0))
                on += 1
            else:
                inside = [f for f in self.faces if str(ref) in (f"F{f}", f"P{self.parts.get(f)}")]
                if not inside:
                    off.append(str(ref))
                    continue
                if mm < self.base:
                    self.fields.append(self._held("SurfacesList", inside, mm, GS.HUGE))
                else:
                    self.coarser.append(self._held("SurfacesList", inside, mm, 0.0))
                on += 1
        self.say(c, on > 0 and not off, f"{mm:g} mm" + (f"; {', '.join(off)} not on the section, so nothing there" if off else ""))

    def _held(self, where: str, tags: list[int], mm: float, outside: float) -> int:
        k = self.f.add("Constant")
        self.f.setNumber(k, "VIn", mm)
        self.f.setNumber(k, "VOut", outside)
        self.f.setNumbers(k, where, tags)
        return int(k)

    def _graded(self, c: dict[str, Any]) -> None:
        said = c.get("from")
        refs = [r for r in (said if isinstance(said, list) else [said]) if isinstance(r, str)]
        edges = [e for r in refs for e in self.on_section(r)]
        near, far, over = (float(c.get(k) or 0) for k in ("near_mm", "far_mm", "over_mm"))
        if edges and near:
            self._near(edges, near, over or None, far or None)
            self.say(c, True, f"{near:g} mm at {', '.join(refs)}, growing away" + (f" to {far:g} mm" if far else ""))
        else:
            self.say(c, False, "a 2D model grades away from an edge on its section; none was named")

    def install(self) -> None:
        k = self.f.add("MathEval")
        self.f.setString(k, "F", f"{self.base:.9g}")
        if self.coarser:
            over = self.f.add("Max")
            self.f.setNumbers(over, "FieldsList", [k, *self.coarser])
            k = over
        top = self.f.add("Min")
        self.f.setNumbers(top, "FieldsList", [k, *self.fields])
        self.f.setAsBackgroundMesh(top)
        for o in ("MeshSizeExtendFromBoundary", "MeshSizeFromPoints", "MeshSizeFromCurvature"):
            self.gmsh.option.setNumber(f"Mesh.{o}", 0)


def _mesh(gmsh, sec: dict[str, Any], sizes: Sizes, triangles: bool, order: int, script: str = "", cores: int = 1) -> str:
    """The section meshed, by gmsh or by Opus's own `script` for it; what the script said."""
    opt = gmsh.option.setNumber
    model = gmsh.model
    # (the section alone: the rest of the part is not meshed)
    model.setVisibility(model.getEntities(), 0)
    model.setVisibility([(2, f) for f in sec["faces"]] + [(1, e) for e in sizes.edges], 1)
    model.setVisibility([(0, p) for _d, p in model.getBoundary([(1, e) for e in sizes.edges], combined=False, oriented=False)], 1)
    opt("Mesh.MeshOnlyVisible", 1)
    sizes.install()
    opt("Mesh.Algorithm", 6)
    if not triangles:
        opt("Mesh.Algorithm", 8)
        opt("Mesh.RecombinationAlgorithm", 1)
        for f in sec["faces"]:
            model.mesh.setRecombine(2, f)
    said = ""
    if script:
        from meshpipeline.engineer import spot as SPOT
        model.mesh.generate(1)
        model.setVisibility(model.getEntities(), 1)
        said = SPOT.scripted(gmsh, list(sec["faces"]), script, cores)
    else:
        model.mesh.generate(2)
    if not triangles and not script:
        for f in sec["faces"]:
            model.mesh.optimize("Laplace2D", dimTags=[(2, f)])
    if order == 2:
        opt("Mesh.SecondOrderIncomplete", 1)
        model.mesh.setOrder(2)
        opt("Mesh.HighOrderOptimize", 0)
    return said


def read(gmsh, sec: dict[str, Any], order: int) -> dict[str, Any]:
    """The finished mesh: nodes (mm, renumbered from 0), blocks of elements {corners: (full rows, face)} and the edges'
    own segments."""
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    row = np.full(int(tags.max()) + 1, -1, np.int64)
    row[tags.astype(np.int64)] = np.arange(len(tags))
    X = xyz.reshape(-1, 3)
    blocks: dict[int, list] = {3: [], 4: []}
    face: dict[int, list] = {3: [], 4: []}
    q: dict[int, list] = {3: [], 4: []}
    for f in sec["faces"]:
        for t, ids, conn in zip(*gmsh.model.mesh.getElements(2, f), strict=True):
            _n, _d, _o, k, _l, corners = gmsh.model.mesh.getElementProperties(int(t))
            blocks[corners].append(row[conn.astype(np.int64)].reshape(-1, k))
            face[corners].append(np.full(len(ids), f))
            q[corners].append(np.array(gmsh.model.mesh.getElementQualities(ids, "minSJ")))
    out: dict[str, Any] = {"X": X, "blocks": []}
    for c in (4, 3):
        if blocks[c]:
            conn = np.vstack(blocks[c])
            if conn.shape[1] != NODES[(c, order)]:
                raise RuntimeError("the mesher made elements of another kind than asked")
            out["blocks"].append({"corners": c, "full": conn, "conn": conn[:, :c], "face": np.concatenate(face[c]),
                                  "sj": np.concatenate(q[c])})
    if not out["blocks"]:
        raise RuntimeError("the mesher made no elements on the section")
    out["edges"] = {}
    for e in sorted(_edges_of(gmsh, sec["faces"])):
        _t, _i, conn = gmsh.model.mesh.getElements(1, e)
        if len(conn):
            k = order + 1
            out["edges"][e] = row[np.concatenate(conn).astype(np.int64)].reshape(-1, k)
    # (only the nodes the section uses, numbered from 0)
    used = np.unique(np.concatenate([b["full"].ravel() for b in out["blocks"]]))
    new = np.full(len(X), -1, np.int64)
    new[used] = np.arange(len(used))
    out["X"] = X[used]
    for b in out["blocks"]:
        b["full"], b["conn"] = new[b["full"]], new[b["conn"]]
    out["edges"] = {e: new[c] for e, c in out["edges"].items()}
    return out


def axes(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The section's own x and y in the part's axes: the part's X (or Y) laid into the plane, right-handed on the normal."""
    n = normal * (1.0 if normal[int(np.argmax(np.abs(normal)))] > 0 else -1.0)
    first = np.eye(3)[0] if abs(n[0]) < 0.9 else np.eye(3)[1]
    u = first - (first @ n) * n
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


def _rows(ids: list[int], per: int = 12) -> str:
    return ",\n".join(", ".join(map(str, ids[i:i + per])) for i in range(0, len(ids), per)) + "\n"


def write_deck(path: Path, mesh: dict[str, Any], sec: Mapping[str, Any], kind: str, order: int, thickness_mm: float | None,
               groups: list[dict[str, Any]]) -> None:
    """The model as an Abaqus / CalculiX input file, in metres: plane elements in the section's own x-y, the parts'
    element sets, and every named group as nodes, element edges (*SURFACE) or elements."""
    u, v = axes(sec["normal"])
    X = (mesh["X"] - sec["origin"]) * 1e-3
    xy = np.c_[X @ u, X @ v]
    code = "CPE" if kind == MA.PLANE_STRAIN else "CPS"
    said = {k: ", ".join(f"{x:.6g}" for x in w) for k, w in (("x", u), ("y", v), ("origin", sec["origin"] * 1e-3))}
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"*HEADING\n{MA.KINDS[kind]}, SI units (m)\n** the model's x is the part's ({said['x']}), its y ({said['y']}), "
                 f"its origin ({said['origin']}) m\n*NODE, NSET=NALL\n")
        fh.writelines(f"{i}, {a:.9g}, {b:.9g}, 0.\n" for i, (a, b) in enumerate(xy.tolist(), start=1))
        at = 1
        part = []
        for b in mesh["blocks"]:
            full = b["full"].copy()
            c = b["corners"]
            p = xy[full[:, :c]]
            turn = np.sum(p[:, :, 0] * np.roll(p[:, :, 1], -1, 1) - np.roll(p[:, :, 0], -1, 1) * p[:, :, 1], axis=1) < 0
            # (a solver wants them counter-clockwise: corners turned round, each side's middle node with its side)
            back = [0, *range(c - 1, 0, -1)] + ([*range(2 * c - 1, c - 1, -1)] if order == 2 else [])
            full[turn] = full[turn][:, back]
            b["deck"] = full
            fh.write(f"*ELEMENT, TYPE={code}{full.shape[1]}, ELSET=EALL\n")
            fh.writelines(f"{at + i}, " + ", ".join(str(n + 1) for n in r) + "\n" for i, r in enumerate(full.tolist()))
            part.append(np.array([sec["parts"].get(int(f), 0) for f in b["face"]]))
            at += len(full)
        part_of = np.concatenate(part)
        for p in sorted(set(part_of.tolist())):
            fh.write(f"*ELSET, ELSET=PART_{p or 1}\n" + _rows((np.flatnonzero(part_of == p) + 1).tolist()))
        for g in groups:
            if g.get("nodes"):
                fh.write(f"*NSET, NSET={g['name']}\n" + _rows([n + 1 for n in g["nodes"]]))
            if g.get("sides"):
                fh.write(f"*SURFACE, NAME={g['name']}_EDGE, TYPE=ELEMENT\n" + "".join(f"{e}, S{s}\n" for e, s in g["sides"]))
            if g.get("elements"):
                fh.write(f"*ELSET, ELSET={g['name']}\n" + _rows(g["elements"]))
        fh.write("** give each part its material and section, for example:\n")
        deep = f"{thickness_mm * 1e-3:.9g}" if thickness_mm else "<thickness, m>"
        for p in sorted(set(part_of.tolist())):
            fh.write(f"** *SOLID SECTION, ELSET=PART_{p or 1}, MATERIAL=MAT_{p or 1}\n** {deep}\n")


def _sides(mesh: dict[str, Any], segments: np.ndarray) -> list[tuple[int, int]]:
    """(element number, its side) of every element side on these edge segments."""
    want = {tuple(sorted(s)) for s in segments[:, :2].tolist()}
    out, at = [], 1
    for b in mesh["blocks"]:
        c, conn = b["corners"], b["deck"][:, :b["corners"]] if "deck" in b else b["conn"]
        for i, r in enumerate(conn.tolist()):
            out += [(at + i, k + 1) for k in range(c) if tuple(sorted((r[k], r[(k + 1) % c]))) in want]
        at += len(conn)
    return out


def _groups(controls: list[dict[str, Any]], mesh: dict[str, Any], sizes: Sizes) -> tuple[list[dict[str, Any]], list[dict]]:
    out, rows = [], []
    faces = np.concatenate([b["face"] for b in mesh["blocks"]])
    for c in (c for c in controls if c.get("op") == "group"):
        refs = [str(r) for r in (c.get("faces") or c.get("edges") or c.get("parts") or [])]
        edges, elements, off = [], set(), []
        for r in refs:
            got = [e for e in sizes.on_section(r) if e in mesh["edges"]]
            inside = [f for f in sizes.faces if r in (f"F{f}", f"P{sizes.parts.get(f)}")]
            edges += got
            elements |= set((np.flatnonzero(np.isin(faces, inside)) + 1).tolist()) if inside else set()
            if not got and not inside:
                off.append(r)
        seg = np.vstack([mesh["edges"][e] for e in edges]) if edges else None
        g = {"name": str(c.get("name")), "elements": sorted(elements),
             "nodes": np.unique(seg).tolist() if seg is not None else [], "segments": seg}
        out.append(g)
        said = ([f"{len(g['nodes']):,} nodes and their element edges"] if edges else []) + \
            ([f"{len(elements):,} elements"] if elements else [])
        rows.append({"id": c.get("id"), "op": "group", "done": bool(said) and not off,
                     "note": (f"{' and '.join(said)} named {c.get('name')!r}" if said else "not written")
                     + (f"; {', '.join(off)} not on the section" if off else "")})
    return out, rows


def facts_of(mesh: dict[str, Any], sec: Mapping[str, Any], kind: str, order: int, thickness_mm: float | None, sizes: Sizes,
             scene: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """The 2D mesh in the engineer's facts (gmsh_facts.mesh_facts' form)."""
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer.routes import sheet_fea as SH
    X = mesh["X"]
    blocks = [{"conn": b["conn"], "kind": "quads" if b["corners"] == 4 else "triangles", "X": X,
               "q": np.minimum(SH.corner_shape(X, b["conn"]), np.where(b["sj"] <= 0, b["sj"], 1.0)),
               "h": CS.of_plane(X, b["conn"]), "w": CS.plane_area(X, b["conn"]), "c": X[b["conn"]].mean(axis=1),
               "v": np.array([sec["parts"].get(int(f), 0) or 1 for f in b["face"]])} for b in mesh["blocks"]]
    H, C, Q = np.concatenate([b["h"] for b in blocks]), np.vstack([b["c"] for b in blocks]), np.concatenate([b["q"] for b in blocks])
    W = np.concatenate([b["w"] for b in blocks])
    own, face = np.concatenate([b["v"] for b in blocks]), np.concatenate([b["face"] for b in mesh["blocks"]])
    n_of = np.concatenate([b["conn"].ravel() for b in blocks])
    starts = np.cumsum([0] + [len(b["conn"]) for b in blocks])
    e_of = np.concatenate([np.repeat(np.arange(len(b["conn"])), b["conn"].shape[1]) + s
                           for b, s in zip(blocks, starts, strict=False)])

    def along(edges: list[int]) -> dict[str, Any]:
        seg = [mesh["edges"][e][:, :2] for e in edges if e in mesh["edges"]]
        if not seg:
            return {"count": 0}
        els = np.unique(e_of[np.isin(n_of, np.unique(np.vstack(seg)))])
        return {**CS.spread(H[els], W[els]), "note": "the elements along it, on the section"}
    out: dict[str, Any] = {"parts": {}, "faces": {}, "edges": {}, "order": order, "elements": int(len(H)), "nodes": int(len(X)),
                           "kinds": {b["kind"]: len(b["h"]) for b in blocks}}
    for p in sorted(set(own.tolist())):
        out["parts"][f"P{p}"] = {**CS.spread(H[own == p], W[own == p]), "min_quality": GF._r(float(Q[own == p].min()), 3)}
    on: dict[int, list[np.ndarray]] = {}
    for f in scene.get("faces") or []:
        t = int(f["id"][1:])
        if t in sizes.faces:
            on[t] = [np.flatnonzero(face == t)]
            out["faces"][f["id"]] = CS.spread(H[face == t], W[face == t])
        else:
            out["faces"][f["id"]] = along(sizes.on_section(f["id"]))
    for e in scene.get("edges") or []:
        out["edges"][e["id"]] = along([int(e["id"][1:])])
    limit = GF.SHAPE_FLOOR
    metric = "scaled Jacobian at each element's corners (1 is ideal, 0 or less is folded)"
    out["quality"] = {"metric": metric, "limit": limit, "min": GF._r(float(Q.min()), 3), "p1": GF._r(float(np.percentile(Q, 1)), 3),
                      "under_limit": int((Q < limit).sum()), "inverted": int((Q <= 0).sum()),
                      "min_by_kind": {b["kind"]: GF._r(float(b["q"].min()), 3) for b in blocks}}
    out["bad_elements"] = SH._worst(blocks, Q, limit, on, metric)
    if (g := SH._neighbour_growth(blocks)) is not None:
        out["growth"] = {**g, "meaning": "the size ratio of two elements that share an edge"}
    u, v = axes(sec["normal"])
    out["sheet"] = {"on": f"{MA.KINDS[kind]}: the part's flat section, one layer of plane elements", "model": kind,
                    "thickness_mm": [GF._r(thickness_mm)] if thickness_mm else [], "x_axis": np.round(u, 6).tolist(),
                    "y_axis": np.round(v, 6).tolist()}
    tri = [np.vstack([b["conn"][:, [0, 1, 2]], b["conn"][:, [0, 2, 3]]]) if b["conn"].shape[1] == 4 else b["conn"] for b in blocks]
    tf = [np.concatenate([m["face"]] * (2 if m["corners"] == 4 else 1)) for m in mesh["blocks"]]
    keep = np.arange(len(H)) if len(H) <= GF.SAMPLE_CAP else np.random.default_rng(0).choice(len(H), GF.SAMPLE_CAP, replace=False)
    return out, {"C": C[keep], "H": H[keep], "W": W[keep], "O": own[keep], "MX": X, "MT": np.vstack(tri).astype(np.int64),
                 "MF": np.concatenate(tf).astype(np.int64)}


#: the commands carried out here; any other is said to do nothing on a 2D model
_USED = ("mesh_as", "size", "graded_size", "growth", "auto_refinement", "elements", "group", "count_target", "engine", "quality_limits")


def _build(job: Mapping[str, Any]) -> None:
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer.routes.base import write_json
    out = Path(job["out"])
    work = out / WORK
    work.mkdir(parents=True, exist_ok=True)
    controls = list(job.get("controls") or [])
    scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    kinds = MA.of(controls, [str(p["id"]) for p in scene.get("parts") or []] or ["P0"])
    kind = next(v["as"] for v in kinds.values() if v["as"] in MA.PLANE)
    result: dict[str, Any] = {"ok": False, "engine": "gmsh", "applied": [], "notes": [], "error": ""}
    t0 = time.monotonic()
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    try:
        other = sorted(p for p, v in kinds.items() if v["as"] not in (kind, MA.LEAVE_OUT))
        if other:
            raise NotFlat(f"a 2D model is the whole mesh: {', '.join(other)} cannot be another kind beside it (leave them out, "
                          "or set every part the same)")
        GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"))
        gmsh.model.occ.synchronize()
        diag = float(scene.get("diag_mm") or 1.0)
        sec = section(gmsh, diag, {int(p[1:]) for p, v in kinds.items() if v["as"] == MA.LEAVE_OUT})
        deep = next((float(v["thickness_mm"]) for v in kinds.values() if v["as"] == kind and v["thickness_mm"]), sec["thickness_mm"])
        el: dict[str, Any] = next((c for c in reversed(controls) if c.get("op") == "elements"), {})
        triangles, order = str(el.get("kind") or "").startswith("tri"), int(el.get("order") or 2)
        own: dict[str, Any] = next((c for c in reversed(controls) if c.get("op") == "script"), {})
        want = None if own else next((int(c["elements"]) for c in reversed(controls) if c.get("op") == "count_target"), None)
        edges = _edges_of(gmsh, sec["faces"])
        scale = 1.0
        for turn in range(3 if want else 1):
            gmsh.model.mesh.clear()
            for t in gmsh.model.mesh.field.list():
                gmsh.model.mesh.field.remove(t)
            sized = [{**c, **{k: float(c[k]) * scale for k in ("size_mm", "near_mm", "far_mm") if c.get(k)}} for c in controls]
            if scale != 1.0 and not any(c.get("op") == "size" and c.get("where") == ["all"] for c in controls):
                from meshpipeline.engineer import gmsh_sizes as GS
                sized.append({"op": "size", "where": ["all"], "size_mm": GS.unset_base_mm(diag) * scale, "id": "count"})
            sizes = Sizes(gmsh, sized, edges, sec["faces"], sec["parts"], diag)
            said = _mesh(gmsh, sec, sizes, triangles, order, str(own.get("code") or ""), int(job.get("machine_cpus") or 1))
            mesh = read(gmsh, sec, order)
            n = sum(len(b["full"]) for b in mesh["blocks"])
            if not want or abs(n - want) <= 0.1 * want or turn == 2:
                break
            scale *= math.sqrt(n / want)
        groups, group_rows = _groups(controls, mesh, sizes)
        for b in mesh["blocks"]:
            b.pop("deck", None)
        write_deck(work / DECK, mesh, sec, kind, order, deep, groups)
        for g in groups:
            if g["segments"] is not None:
                g["sides"] = _sides(mesh, g["segments"])
        write_deck(work / DECK, mesh, sec, kind, order, deep, groups)
        gmsh.option.setNumber("Mesh.MshFileVersion", 4.1)
        for p in sorted(set(sec["parts"].values())):
            gmsh.model.addPhysicalGroup(2, [f for f, v in sec["parts"].items() if v == p], name=f"Part_{p or 1}")
        gmsh.option.setNumber("Mesh.ScalingFactor", 1e-3)
        gmsh.write(str(work / MSH))
        facts, arrays = facts_of(mesh, sec, kind, order, deep, sizes, scene)
        rows = [r for r in sizes.rows if r["id"] != "count"] + group_rows
        for c in controls:
            if c.get("op") == "mesh_as":
                rows.append({"id": c.get("id"), "op": "mesh_as", "done": True, "note": f"{MA.KINDS[str(c.get('as'))]}, on the "
                             f"flat section" + (f", {deep:g} mm thick" if deep else "; no thickness given")})
            elif c.get("op") == "elements":
                made = ", ".join(f"{v:,} {k}" for k, v in facts["kinds"].items())
                rows.append({"id": c.get("id"), "op": "elements", "done": True,
                             "note": f"{made}, {'quadratic' if order == 2 else 'linear'}"})
            elif own and c is own:
                rows.append({"id": c.get("id"), "op": "script", "done": True, "note": said})
            elif c.get("op") == "count_target":
                rows.append({"id": c.get("id"), "op": "count_target", "done": abs(n - int(c["elements"])) <= 0.15 * int(c["elements"]),
                             "note": f"{n:,} elements against the {int(c['elements']):,} asked"})
            elif c.get("op") not in _USED:
                rows.append({"id": c.get("id"), "op": c.get("op"), "done": False,
                             "note": f"a 2D model has no use for {str(c.get('op')).replace('_', ' ')}; nothing changed for it"})
        from meshpipeline.engineer.routes.gmsh_fea import _limits
        _limits(controls, facts, rows, solid=False)
        order_of = {c.get("id"): i for i, c in enumerate(controls)}
        result["applied"] = sorted(rows, key=lambda r: order_of.get(r["id"], 0))
        np.savez_compressed(out / "mesh_facts.npz", **arrays)
        write_json(out / "mesh_facts.json", facts)
        write_json(work / RECORD, {"model": kind, "thickness_mm": deep, "order": order, "kinds": facts["kinds"],
                                   "bounds_m": [*(mesh["X"].min(0) * 1e-3).tolist(), *(mesh["X"].max(0) * 1e-3).tolist()],
                                   "groups": [{"name": g["name"], "nodes": len(g["nodes"]), "elements": len(g["elements"])}
                                              for g in groups]})
        result.update(ok=True, elements=facts["elements"], mesh_path=str(work / MSH), facts_path=str(out / "mesh_facts.json"),
                      arrays_path=str(out / "mesh_facts.npz"), surface={k: facts["kinds"].get(k, 0) for k in ("triangles", "quads")},
                      tool={"name": "gmsh", "version": str(gmsh.__version__)})
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        logger.warning("the 2D build failed", exc_info=True)
        result["error"] = str(exc) if isinstance(exc, NotFlat) else f"{type(exc).__name__}: {exc}"
    finally:
        gmsh.finalize()
        result["seconds"] = round(time.monotonic() - t0, 2)
        write_json(out / "result.json", result)


def build(route: Any, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float) -> Any:
    """The parent's side: the build in a child of its own (sheet_fea.build's way)."""
    from meshpipeline.engineer.routes import sheet_fea
    return sheet_fea.build(route, run_dir, build_id, controls, stall_s=stall_s, module=MODULE)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO)
    _build(json.loads(Path(argv[0]).read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


__all__ = ["DECK", "MSH", "RECORD", "WORK", "NotFlat", "axes", "build", "facts_of", "section", "write_deck"]
