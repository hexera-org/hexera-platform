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

from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.engineer import mesh_as as MA
from meshpipeline.engineer import mesh_back as BACK
from meshpipeline.engineer import plane_spot as PS
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import plane_rework as REWORK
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
                 diag: float, rims: Mapping[int, list[int]] | None = None):
        from meshpipeline.engineer import gmsh_sizes as GS
        self.gmsh, self.edges, self.faces, self.parts = gmsh, edges, faces, parts
        self.rims = dict(rims or {})            # {a face of the part off the section: its edges on it}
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
            return list(self.rims.get(int(ref[1:]), []))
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
        from meshpipeline.engineer import gmsh_sizes as GS
        GS.set_background(self.gmsh, top)


def _whole(gmsh, sec: dict[str, Any], order: int, out: Path, diag: float) -> dict[str, Any]:
    """The section's mesh as it stands in the model, checked, its elements' sides laid on the CAD when they are quadratic. It is
    kept first (what a fix goes on from), whether it passes or is a stop."""
    SPOT.keep(gmsh, out)
    stop = PS.check(gmsh, sec["faces"], sec["normal"], sec["origin"], diag)
    if order == 2:
        gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
        gmsh.option.setNumber("Mesh.HighOrderOptimize", 0)
        gmsh.model.mesh.setOrder(2)
    mesh = read(gmsh, sec, order)
    REWORK.keep(out / WORK, mesh)
    if (stop := stop or PS.bent(mesh["X"], mesh["blocks"])) is not None:
        raise stop
    return mesh


def _section(gmsh, job: Mapping[str, Any], controls: list[dict[str, Any]], scene: Mapping[str, Any], diag: float, leave_out: set[int],
             out: Path) -> tuple[dict[str, Any], set[int], dict[int, list[int]], str]:
    """(the section, its edges, {a face of the part off it: its edges on it}, what a script that drew it said), alone in the
    model. A part with no one section stops there, unless Opus's script draws one (plane_spot.drawn)."""
    draw = next((c for c in reversed(controls) if c.get("op") == PS.OP and c.get("how") == "draw"), None)
    refs = [t for _d, t in gmsh.model.getEntities(2)]
    said = ""
    if draw is None:
        sec = section(gmsh, diag, leave_out)
        edges = _edges_of(gmsh, sec["faces"])
        rims = {f: on for f in refs if f not in sec["faces"] and (on := sorted(_edges_of(gmsh, [f]) & edges))}
    else:
        path = out / PS.DRAWN
        said = PS.drawn(gmsh, str(draw.get("code") or ""), path)
        new = [t for d, t in gmsh.model.occ.importShapes(str(path), highestDimOnly=False) if d == 2]
        gmsh.model.occ.synchronize()
        flat = {f: n for f in new if (n := _normal(gmsh, f)) is not None}
        at = {f: np.array(gmsh.model.occ.getCenterOfMass(2, f), float) for f in flat}
        first = next(iter(flat), None)
        if len(flat) != len(new) or first is None or any(
                abs(abs(float(flat[f] @ flat[first])) - 1) > SQUARE or abs(float((at[f] - at[first]) @ flat[first])) > SAME_PLANE * diag
                for f in flat):
            raise NotFlat("the script's faces are not flat and in one plane")
        sec = {"faces": sorted(flat), "parts": dict.fromkeys(flat, 0), "normal": flat[first], "origin": at[first], "thickness_mm": None}
        edges = _edges_of(gmsh, sec["faces"])
        rims = PS.lying_on(gmsh, refs, edges, SAME_PLANE * diag)
    PS.alone(gmsh, sec["faces"], edges)
    return sec, edges, rims, said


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
               groups: list[dict[str, Any]], *, source: str = "") -> None:
    """The model as an Abaqus / CalculiX input file, in metres: plane elements in the section's own x-y, the parts'
    element sets, and every named group as nodes, element edges (*SURFACE) or elements."""
    u, v = axes(sec["normal"])
    X = (mesh["X"] - sec["origin"]) * 1e-3
    xy = np.c_[X @ u, X @ v]
    code = "CPE" if kind == MA.PLANE_STRAIN else "CPS"
    said = {k: ", ".join(f"{x:.6g}" for x in w) for k, w in (("x", u), ("y", v), ("origin", sec["origin"] * 1e-3))}
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"*HEADING\n{MA.KINDS[kind]}, SI units (m)\n" + (f"** Source: {source}\n" if source else "") + f"** the model's x is the part's ({said['x']}), its y ({said['y']}), "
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
    bad = np.flatnonzero(Q < limit)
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
    first = np.cumsum([0, *(len(b["conn"]) for b in blocks)])
    of = [np.tile(np.arange(len(b["conn"])) + at, 2 if b["conn"].shape[1] == 4 else 1) for at, b in zip(first, blocks, strict=False)]
    keep = np.arange(len(H)) if len(H) <= GF.SAMPLE_CAP else np.random.default_rng(0).choice(len(H), GF.SAMPLE_CAP, replace=False)
    return out, {"C": C[keep], "H": H[keep], "W": W[keep], "O": own[keep], "MX": X, "MT": np.vstack(tri).astype(np.int64),
                 "MF": np.concatenate(tf).astype(np.int64), "ME": np.concatenate(of).astype(np.int64),
                 "BC": C[bad], "BH": H[bad], "BQ_shape": Q[bad]}


#: the commands carried out here; any other is said to do nothing on a 2D model
_USED = ("mesh_as", "size", "graded_size", "growth", "auto_refinement", "elements", "group", "count_target", "engine", "quality_limits",
         "rework", PS.OP)
#: a mesh is this near the count asked (its share of it) before its sizes are corrected, once, for the count
COUNT_NEAR = 0.1


def _sized(controls: list[dict[str, Any]], scale: float, diag: float) -> list[dict[str, Any]]:
    """The commands with every size times `scale` (the one correction for a count)."""
    if scale == 1.0:
        return controls
    from meshpipeline.engineer import gmsh_sizes as SIZES
    out = [{**c, **{k: float(c[k]) * scale for k in ("size_mm", "near_mm", "far_mm") if c.get(k) and c.get("op") in ("size", "graded_size")}}
           for c in controls]
    if not any(c.get("op") == "size" and c.get("where") == ["all"] for c in controls):
        out.append({"op": "size", "where": ["all"], "size_mm": SIZES.unset_base_mm(diag) * scale, "id": "count"})
    return out


def _scale_of(folder: Path) -> float:
    """What a build's sizes were multiplied by for its count: a build that goes on from its mesh has the same ones."""
    for got in (SPOT.read(folder), _json(folder / WORK / RECORD)):
        if (got or {}).get("size_factor"):
            return float(got["size_factor"])
    return 1.0


def _json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _build(job: Mapping[str, Any]) -> None:
    import gmsh

    from meshpipeline.cad.part_name import in_a_deck
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer.routes.base import write_json
    from meshpipeline.engines.determinism import job_cpus
    out = Path(job["out"])
    work = out / WORK
    work.mkdir(parents=True, exist_ok=True)
    controls = list(job.get("controls") or [])
    scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    kinds = MA.of(controls, [str(p["id"]) for p in scene.get("parts") or []] or ["P0"])
    kind = next(v["as"] for v in kinds.values() if v["as"] in MA.PLANE)
    source = in_a_deck(str(job.get("file") or ""))
    result: dict[str, Any] = {"ok": False, "engine": "gmsh", "applied": [], "notes": [], "error": ""}
    t0 = time.monotonic()
    scale, sec = 1.0, None
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    try:
        other = sorted(p for p, v in kinds.items() if v["as"] not in (kind, MA.LEAVE_OUT))
        if other:
            raise NotFlat(f"a 2D model is the whole mesh: {', '.join(other)} cannot be another kind beside it (leave them out, "
                          "or set every part the same)")
        GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"),
                kept=Path(job["scene"]).parent, scene=scene)
        gmsh.model.occ.synchronize()
        diag = float(scene.get("diag_mm") or 1.0)
        fixes = [c for c in SPOT.of(controls) if c.get("how") != "draw"]
        sec, edges, rims, drew = _section(gmsh, job, controls, scene, diag, {int(p[1:]) for p, v in kinds.items() if v["as"] == MA.LEAVE_OUT},
                                          out)
        deep = next((float(v["thickness_mm"]) for v in kinds.values() if v["as"] == kind and v["thickness_mm"]), sec["thickness_mm"])
        el: dict[str, Any] = next((c for c in reversed(controls) if c.get("op") == "elements"), {})
        triangles, order = str(el.get("kind") or "").startswith("tri"), int(el.get("order") or 2)
        own: dict[str, Any] = GS.of(controls, PS.STAGE) or {}
        want = next((int(c["elements"]) for c in reversed(controls) if c.get("op") == "count_target"), None)
        base, counted = "", ""
        said: list[str] = []
        base_rows: list[dict[str, Any]] = []
        changes: list[dict[str, Any]] = []
        last = next((str(c.get("op")) for c in reversed(controls) if c.get("op") in ("rework", PS.OP)), "")
        if last == "rework":
            base, was, base_rows = REWORK.base_of(out, controls, WORK)
            scale = _scale_of(out.parent / base)
            with np.load(Path(job["scene"]).with_suffix(".npz")) as z:
                surface = z["X"], z["T"], z["F"]
            made, changes = REWORK.changed(gmsh, base, was, sec, controls, order, deep, surface, lambda fs: _edges_of(gmsh, fs),
                                           PS.bad_places(out.parent / base))
            sizes = Sizes(gmsh, _sized(controls, scale, diag), edges, sec["faces"], sec["parts"], diag, rims)
            result["applied"] = changes
            REWORK.into_model(gmsh, REWORK.straight(made), 1)
            SPOT.keep(gmsh, out)
            REWORK.keep(work, made)
            stop = PS.check(gmsh, sec["faces"], sec["normal"], sec["origin"], diag)
            REWORK.into_model(gmsh, made, order)
            mesh = read(gmsh, sec, order)
            if (stop := stop or PS.bent(mesh["X"], mesh["blocks"])) is not None:
                raise stop
        else:
            before = PS.base_of(out.parent.parent, controls)
            if before is not None:
                base_rows, scale = _json(before / "result.json").get("applied") or [], _scale_of(before)
            # (the count is corrected once, on a whole mesh of our own: never one a script, a fix or an earlier build made)
            for turn in range(2 if want and not own and not fixes else 1):
                gmsh.model.mesh.clear()
                for t in gmsh.model.mesh.field.list():
                    gmsh.model.mesh.field.remove(t)
                sizes = Sizes(gmsh, _sized(controls, scale, diag), edges, sec["faces"], sec["parts"], diag, rims)
                sizes.install()
                said = PS.make(gmsh, sec["faces"], triangles, script=str(own.get("code") or ""), fixes=fixes, base=before, cores=job_cpus(),
                               stop=next((SPOT.read(out.parent / str(c["base"])) for c in (own, *reversed(fixes)) if c.get("base")), None))
                result["applied"] = [{"id": c.get("id"), "op": PS.OP, "done": True, "note": s} for c, s in zip(fixes, said, strict=False)]
                mesh = _whole(gmsh, sec, order, out, diag)
                n = sum(len(b["full"]) for b in mesh["blocks"])
                if not want or own or fixes or turn or abs(n - want) <= COUNT_NEAR * want:
                    break
                scale = math.sqrt(n / want)
                counted = f"{n:,} at the sizes set, so every size was made {scale:.3g} times as big, once: "
        n = sum(len(b["full"]) for b in mesh["blocks"])
        groups, group_rows = _groups(controls, mesh, sizes)
        for b in mesh["blocks"]:
            b.pop("deck", None)
        write_deck(work / DECK, mesh, sec, kind, order, deep, groups, source=source)
        for g in groups:
            if g["segments"] is not None:
                g["sides"] = _sides(mesh, g["segments"])
        write_deck(work / DECK, mesh, sec, kind, order, deep, groups, source=source)
        gmsh.option.setNumber("Mesh.MshFileVersion", 4.1)
        for p in sorted(set(sec["parts"].values())):
            gmsh.model.addPhysicalGroup(2, [f for f, v in sec["parts"].items() if v == p], name=f"Part_{p or 1}")
        gmsh.option.setNumber("Mesh.ScalingFactor", 1e-3)
        gmsh.write(str(work / MSH))
        result["in_file"] = BACK.counted(gmsh, 2)
        facts, arrays = facts_of(mesh, sec, kind, order, deep, sizes, scene)
        if off := PS.gap(gmsh, mesh, order):
            facts["gap_to_cad"] = off
        rows = [r for r in sizes.rows if r["id"] != "count"] + group_rows
        for c in controls:
            if c.get("op") == "mesh_as":
                rows.append({"id": c.get("id"), "op": "mesh_as", "done": True, "note": f"{MA.KINDS[str(c.get('as'))]}, on the "
                             f"flat section" + (f", {deep:g} mm thick" if deep else "; no thickness given")})
            elif c.get("op") == "elements":
                made_of = ", ".join(f"{v:,} {k}" for k, v in facts["kinds"].items())
                rows.append({"id": c.get("id"), "op": "elements", "done": True,
                             "note": f"{made_of}, {'quadratic' if order == 2 else 'linear'}"})
            elif c.get("op") == "count_target":
                rows.append({"id": c.get("id"), "op": "count_target", "done": abs(n - int(c["elements"])) <= 0.15 * int(c["elements"]),
                             "note": f"{counted}{n:,} elements against the {int(c['elements']):,} asked"})
            elif c.get("op") == PS.OP:
                k = next((i for i, x in enumerate(fixes) if x is c), None)
                was_ = next((r for r in base_rows if r.get("id") == c.get("id")), None)
                rows.append({"id": c.get("id"), "op": PS.OP, "done": True,
                             "note": drew if k is None else str((was_ or {}).get("note") or (said[k] if k < len(said) else ""))})
            elif c.get("op") == "rework" and last != "rework":
                was_ = next((r for r in base_rows if r.get("id") == c.get("id")), None)
                rows.append(was_ or {"id": c.get("id"), "op": "rework", "done": False,
                                     "note": f"it changed {c.get('base')}, and this build meshed the section again: set it on this one"})
            elif c.get("op") == GS.OP:
                rows.append({"id": c.get("id"), "op": GS.OP, "done": c is own, "note": "; ".join(said) if c is own else GS.OTHER})
            elif c.get("op") not in _USED:
                rows.append({"id": c.get("id"), "op": c.get("op"), "done": False,
                             "note": f"a 2D model has no use for {str(c.get('op')).replace('_', ' ')}; nothing changed for it"})
        from meshpipeline.engineer.routes.gmsh_fea import _limits
        _limits(controls, facts, rows, solid=False)
        if base:
            # (what every other command came to is the base's own: only the places changed)
            mine = {str(r["id"]): r for r in base_rows}
            rows = [*(mine.get(str(r["id"]), r) if r["op"] not in ("group", "quality_limits") else r for r in rows), *changes]
        order_of = {c.get("id"): i for i, c in enumerate(controls)}
        result["applied"] = sorted(rows, key=lambda r: order_of.get(r["id"], 0))
        np.savez_compressed(out / "mesh_facts.npz", **arrays)
        write_json(out / "mesh_facts.json", facts)
        write_json(work / RECORD, {"model": kind, "thickness_mm": deep, "order": order, "kinds": facts["kinds"],
                                   "size_factor": scale, "bounds_m": [*(mesh["X"].min(0) * 1e-3).tolist(), *(mesh["X"].max(0) * 1e-3).tolist()],
                                   "groups": [{"name": g["name"], "nodes": len(g["nodes"]), "elements": len(g["elements"])}
                                              for g in groups]})
        result.update(ok=True, **({"reworked": base} if base else {}), elements=facts["elements"], mesh_path=str(work / MSH), facts_path=str(out / "mesh_facts.json"),
                      arrays_path=str(out / "mesh_facts.npz"), surface={k: facts["kinds"].get(k, 0) for k in ("triangles", "quads")},
                      tool={"name": "gmsh", "version": str(gmsh.__version__)})
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        logger.warning("the 2D build stopped", exc_info=True)
        result["error"] = str(exc) if isinstance(exc, (NotFlat, SPOT.Stopped)) else f"{type(exc).__name__}: {exc}"
        if not isinstance(exc, REWORK.NotReworked):
            _stopped(gmsh, exc, out, scene, sec, scale)
        else:
            result["error"] = (f"the rework could not run: {exc}. Nothing was built. Drop the rework for a whole build, or rework "
                               "another build")
            result["applied"] = [{"id": c.get("id"), "op": "rework", "done": False, "note": str(exc)}
                                 for c in job.get("controls") or [] if c.get("op") == "rework"]
    finally:
        gmsh.finalize()
        result["seconds"] = round(time.monotonic() - t0, 2)
        write_json(out / "result.json", result)


def _stopped(gmsh, exc: Exception, out: Path, scene: Mapping[str, Any], sec: Mapping[str, Any] | None, scale: float) -> None:
    """The stop written beside the build: its places, the reason as the mesher (or the check) gives it, and what is kept."""
    if isinstance(exc, NotFlat):
        stop = SPOT.Stopped(str(exc), [], [], [], kind=PS.NO_SECTION)
    elif isinstance(exc, SPOT.Stopped):
        stop = exc
    else:
        stop = SPOT.failed(gmsh, exc)
        stop.kind = PS.FACE
    if sec is None:
        SPOT.say(out, stop, dict(scene), stage=PS.STAGE, kept=[])
        return
    if stop.kind not in (PS.SHAPE, PS.CURVING) and any(len(e) for e in gmsh.model.mesh.getElements(1)[1]):
        SPOT.keep(gmsh, out)
    bare = SPOT.empty(gmsh) & set(sec["faces"])
    made = [f"F{f}" for f in sec["faces"] if f not in bare]
    from meshpipeline.engineer import picture_set as PIC
    SPOT.say(out, stop, dict(scene), stage=PS.STAGE, size_factor=scale, mesh_kept=not bare, kept=["the section's edges", *made] if made else [],
             **({"reach_mm": PIC.reach_of(stop.size)} if stop.size else {}))


def build(route: Any, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float) -> Any:
    """The parent's side: the build in a child of its own (sheet_fea.build's way). One that died or hung is a stop at the face its
    log ends on."""
    from meshpipeline.engineer.routes import sheet_fea
    r = sheet_fea.build(route, run_dir, build_id, controls, stall_s=stall_s, module=MODULE, who="the 2D section's mesher")
    folder = run_dir / "builds" / build_id
    if r.ok:
        why, _gone = BACK.missing(folder, _json(folder / "result.json"))
        if why:         # (a stop of this step: session._reaches_opus writes it down)
            r.ok, r.mesh_path, r.error = False, "", why
            return r
    out = run_dir / "builds" / build_id
    if not r.ok and SPOT.read(out) is None and not any(c.get("op") == "rework" for c in controls):
        stop = SPOT.from_log(out, str(r.error), threads=1)
        if stop.faces:
            base = PS.base_of(run_dir, controls)
            if base is not None and not (out / SPOT.SURFACE).exists():
                stop = SPOT.Stopped(f"this fix did not work ({stop}); the section is as it was in {base.name}", stop.faces, [], [], kind=PS.FIX)
            SPOT.say(out, stop, _json(run_dir / "scene" / "scene.json"), stage=PS.STAGE)
    return r


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO)
    _build(json.loads(Path(argv[0]).read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


__all__ = ["DECK", "MSH", "RECORD", "WORK", "NotFlat", "axes", "build", "facts_of", "section", "write_deck"]
