# Responsibility: A shell mesh by Opus's own hand where nothing stands round the spot to join it to: a surface that is one
# face (alone), and a part whose walls could not be read into a mid-surface at all (from_part). And the surfaces its hand
# draws between walls that do not meet (between).
# Boundaries: asking is engines/shell_spot's; the script runs locked down (sandbox/picture_jail); a mesh is taken only when
# it lies where the face or the middle of the metal is and covers it, else why not is told back to Opus.
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engines import shell_spot as SPOT
from meshpipeline.engines.shell_mesh import ShellMesh

logger = logging.getLogger(__name__)

#: elements of one wall whose thickness is measured (spread over it), and the shares of the wall within which their
#: middles must lie on the middle of the metal
MEASURED = 200
#: elements of one surface a script leaves that are looked at to tell which wall it lies on
SAMPLED = 9
OFF_MIDDLE = 0.1


class Whole(RuntimeError):
    """The whole shell mesh is made: the mesher has nothing left to do."""

    def __init__(self, mesh: ShellMesh):
        super().__init__("the shell was meshed by Opus's own script")
        self.mesh = mesh


def _empty() -> ShellMesh:
    return ShellMesh(xyz=np.zeros((0, 3)), quads=np.zeros((0, 4), np.int64), trias=np.zeros((0, 3), np.int64),
                     wall=np.zeros(0), mid=[], part=[], groups={}, notes=[])


def _areas(xyz: np.ndarray, conn: np.ndarray) -> np.ndarray:
    if not len(conn):
        return np.zeros(0)
    p = xyz[conn]
    if conn.shape[1] == 3:
        return 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    return 0.5 * np.linalg.norm(np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]), axis=1)


def _torn(tris: np.ndarray, quads: np.ndarray) -> str:
    """What makes elements no mesh ("" when they are one): an element that uses a node twice, or none at all."""
    if not len(tris) + len(quads):
        return "the script left no triangles or quads"
    for e in (tris, quads):
        s = np.sort(e, axis=1)
        if len(e) and (s[:, 1:] == s[:, :-1]).any():
            return "an element uses one node twice"
    return ""


# ------------------------------------------------------------------------------------------------- a surface of one face
def alone(face: Path, record: dict, spot: dict[str, Any], a: dict[str, Any]) -> ShellMesh | str:
    """The mesh of a surface that is one face, as Opus said: "fill", triangles over its own edges divided at size_mm;
    "script", its own. Why not, when it does not cover the face."""
    mesh, mid = _empty(), spot["faces"][0] if spot["faces"] else ""
    with tempfile.TemporaryDirectory(prefix="shell_spot_") as tmp:
        d = Path(tmp)
        if a["how"] == "fill":
            ok, words = SPOT._apart("ring", {"brep": str(face), "mm": spot["mm_per_unit"], "size": float(a["size_mm"]),
                                             "out": tmp}, d)
            if not ok:
                return f"its edges could not be divided ({words})"
            with np.load(d / "ring.npz") as f:
                xyz, seg = f["xyz"], f["seg"]
            loops = SPOT._loops(xyz, SPOT.runs_of({(min(p), max(p)) for p in seg.tolist()}))
            if len(loops) != 1 or len(loops[0]) > SPOT.FILL_NODES:
                return (f"it has {len(loops)} edge loop(s) and up to {max(map(len, loops), default=0)} nodes round it: too "
                        "much for triangles over its edges alone")
            tris, quads = np.array(SPOT.fan(xyz, loops[0]), dtype=np.int64), np.zeros((0, 4), np.int64)
        else:
            got = SPOT._scripted(mesh, [], face, spot, str(a["code"]), d)
            if isinstance(got, str):
                return got
            tris, quads, xyz = got
    why = _torn(tris, quads)
    if why:
        return why
    made = float(_areas(xyz, tris).sum() + _areas(xyz, quads).sum())
    if abs(made - spot["area_mm2"]) > SPOT.AREA * spot["area_mm2"]:
        return f"the new mesh covers {made:.4g} mm2 where the face is {spot['area_mm2']:.4g} mm2"
    SPOT.add(mesh, tris, quads, xyz, record, mid)
    _grouped(mesh)
    mesh.notes.append(f"{mid}: {a.get('why') or 'meshed by hand'}")
    return mesh


def _grouped(mesh: ShellMesh) -> None:
    for names in (mesh.mid, mesh.part):
        for name in dict.fromkeys(names):
            mesh.groups[name] = np.array([i for i, x in enumerate(names) if x == name], dtype=np.int64)


# ------------------------------------------------------------------------------------------------- a part, from its metal
def from_part(part: Path, spot: dict[str, Any], a: dict[str, Any], record: dict) -> tuple[ShellMesh, dict] | str:
    """The shell mesh of the part whose mid-surface could not be made, by Opus's own script on the part itself: each
    surface the script leaves is one wall, its thickness measured in the metal, and the record says so. Why not, when the
    mesh does not lie in the middle of the walls or misses part of them."""
    from OCP.TopAbs import TopAbs_FACE

    from meshpipeline.cad import fea_assembly as FA
    from meshpipeline.cad import midsurface as ms

    shape = _in_mm(SPOT._read(part), float(spot["mm_per_unit"]))
    solids = _solids(shape)
    if not solids:
        return "the part has no solid body to measure walls in"
    fmap = ms._map(shape, TopAbs_FACE)
    names = FA.global_face_names(shape) if len(solids) > 1 else [f"Face_{k}" for k in range(1, fmap.Extent() + 1)]
    got = _drawn(shape, str(a["code"]))
    if isinstance(got, str):
        return got
    xyz, walls = got
    metal = [_Metal(s) for s in solids]
    mids: list[dict[str, Any]] = []
    metal_mm3 = 0.0
    for n, (t, q) in enumerate(walls, start=1):
        stands = _wall_of(xyz, t, q, metal)
        if isinstance(stands, str):
            return f"surface {n} of the script's: {stands}"
        body, wall = stands
        area = float(_areas(xyz, t).sum() + _areas(xyz, q).sum())
        metal_mm3 += area * wall
        between = sorted({fmap.FindIndex(f) for f in _skin_of(xyz, t, q, metal[body], wall)} - {0})
        mids.append({"id": f"Mid_{n}", "body": f"Part_{body + 1}", "faces": [names[k - 1] for k in between], "kind": "script",
                     "thickness_mm": round(wall, 6), "thickness_mean_mm": round(wall, 6), "area_mm2": round(area, 6)})
    held = {m["body"] for m in mids}
    volume = sum(ms._volume(s) for k, s in enumerate(solids) if f"Part_{k + 1}" in held)
    if abs(metal_mm3 - volume) > 2.0 * SPOT.AREA * volume:
        return (f"its walls hold {metal_mm3:.4g} mm3 of metal where the part has {volume:.4g} mm3: "
                + ("walls are missing" if metal_mm3 < volume else "walls overlap or are counted twice"))
    mesh = _empty()
    mesh.xyz = xyz
    mesh.trias, mesh.quads = np.vstack([t for t, _q in walls]), np.vstack([q for _t, q in walls])
    for k in (1, 0):                                    # (quads first: ShellMesh's own order)
        for m, w in zip(mids, walls, strict=True):
            mesh.mid += [m["id"]] * len(w[k])
            mesh.part += [m["body"]] * len(w[k])
            mesh.wall = np.append(mesh.wall, np.full(len(w[k]), m["thickness_mm"]))
    _grouped(mesh)
    mesh.notes.append((f"The mid-surface could not be made ({spot['why']})" if spot["why"] else "The whole sheet is drawn and meshed by a script")
                      + f"; {a.get('why') or 'it was drawn by hand'}")
    new = {**record, "mids": mids, "surface_faces": [m["id"] for m in mids], "complete": len(held) == len(solids),
           "bodies": [{**b, "verdict": "shell", "why": ""} if b["body"] in held else b for b in record["bodies"]],
           "notes": [mesh.notes[-1]]}
    new.pop("stopped_at", None)
    return mesh, new


def _drawn(shape, code: str) -> tuple[np.ndarray, list[tuple[np.ndarray, np.ndarray]]] | str:
    """Opus's script run on `shape` (mm): (the nodes, the triangles and quads of each surface it left), or why there are none."""
    from OCP.BRepTools import BRepTools

    from meshpipeline.sandbox import picture_jail as JAIL

    with tempfile.TemporaryDirectory(prefix="shell_spot_") as tmp:
        d = Path(tmp)
        BRepTools.Write_s(shape, str(d / "open.brep"))
        run = JAIL.run_mesh(code, (d / "open.brep").read_bytes(), d / "mesh.npz", dim=2, cores=SPOT.CORES[0])
        if not run.ok:
            return run.why()
        with np.load(d / "mesh.npz", allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    if not np.isfinite(z["xyz"]).all():
        return "the script's mesh holds points that are not numbers"
    at = {int(t): i for i, t in enumerate(z["node_tags"])}
    by: dict[int, dict[int, list]] = {}
    for i, kind, p, q in z["blocks"]:
        if int(z["entities"][int(i)][0]) != 2:
            continue
        if int(kind) not in (2, 3):
            return "a shell takes 3-node triangles and 4-node quads only"
        k = 3 if int(kind) == 2 else 4
        by.setdefault(int(i), {3: [], 4: []})[k].append(
            np.array([at[int(n)] for n in z["conn"][int(p):int(q)]], dtype=np.int64).reshape(-1, k))
    walls = [(np.vstack([np.zeros((0, 3), np.int64), *got[3]]), np.vstack([np.zeros((0, 4), np.int64), *got[4]])) for got in by.values()]
    why = _torn(np.vstack([np.zeros((0, 3), np.int64), *(t for t, _q in walls)]), np.vstack([np.zeros((0, 4), np.int64), *(q for _t, q in walls)]))
    if why:
        return why
    # (the nodes of the mesh alone: gmsh hands out those of the part's own corners too, and the mesh was told as large as the part)
    xyz = z["xyz"].reshape(-1, 3)
    used = np.unique(np.concatenate([c.reshape(-1) for w in walls for c in w] or [np.zeros(0, np.int64)]))
    now = np.full(len(xyz), -1, dtype=np.int64)
    now[used] = np.arange(len(used))
    return xyz[used], [(now[t], now[q]) for t, q in walls]


def on_surface(surface: Path, spot: dict[str, Any], a: dict[str, Any], record: dict) -> tuple[ShellMesh, dict] | str:
    """The shell mesh of a surface the mesher could not mesh, by Opus's own script on that surface: each piece the script
    leaves is more of the wall it lies on, with that wall's name and thickness. Why not, when it does not lie on the
    surface or cover it."""
    from meshpipeline.cad import midsurface as ms

    shape = _in_mm(SPOT._read(surface), float(spot["mm_per_unit"]))
    faces = ms._faces(shape)
    got = _drawn(shape, str(a["code"]))
    if isinstance(got, str):
        return got
    xyz, walls = got
    owner = _on_faces(faces, xyz, walls)
    if isinstance(owner, str):
        return owner
    made = sum(float(_areas(xyz, t).sum() + _areas(xyz, q).sum()) for t, q in walls)
    area = sum(SPOT.place(f)[1] for f in faces)
    if abs(made - area) > SPOT.AREA * area:
        return f"the new mesh covers {made:.4g} mm2 where the surface has {area:.4g} mm2"
    mesh = _empty()
    mesh.wall = np.zeros(0)
    for (t, q), k in zip(walls, owner, strict=True):
        SPOT.add(mesh, t, q, np.zeros((0, 3)), record, str(record["surface_faces"][k]))
    mesh.xyz, mesh.groups = xyz, {}
    _grouped(mesh)
    mesh.notes.append(f"The mesher stopped ({spot['why']}); {a.get('why') or 'the surface was meshed by hand'}")
    return mesh, record


def _on_faces(faces: list, xyz: np.ndarray, walls: list) -> list[int] | str:
    """The face each surface of a script's lies on, by the middles of elements spread over it; which lies on none."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    boxes = []
    for f in faces:
        box = Bnd_Box()
        BRepBndLib.Add_s(f, box)
        boxes.append(box.Get())
    lim = np.asarray(boxes, dtype=float).reshape(-1, 6)
    out = []
    for n, (tris, quads) in enumerate(walls, start=1):
        rows = [xyz[e] for c in (quads, tris) for e in c]
        votes: dict[int, int] = {}
        for i in np.unique(np.linspace(0, len(rows) - 1, min(SAMPLED, len(rows))).astype(int)):
            p, near = rows[i].mean(axis=0), SPOT.ON_CAD * float(np.linalg.norm(np.ptp(rows[i], axis=0)))
            v = BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, p))).Vertex()
            off = {}
            for k in np.flatnonzero(((p >= lim[:, :3] - near) & (p <= lim[:, 3:] + near)).all(axis=1)):
                d = BRepExtrema_DistShapeShape(v, faces[k])
                if d.IsDone() and d.Value() <= near:
                    off[int(k)] = d.Value()
            if off:
                k = min(off, key=off.__getitem__)
                votes[k] = votes.get(k, 0) + 1
        if not votes:
            return f"surface {n} of the script's does not lie on the surface it was given, near {tuple(np.round(rows[0].mean(axis=0), 2).tolist())} mm"
        out.append(max(votes, key=votes.__getitem__))
    return out


def _solids(shape) -> list:
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad import midsurface as ms

    m = ms._map(shape, TopAbs_SOLID)
    return [TopoDS.Solid_s(m.FindKey(i)) for i in range(1, m.Extent() + 1)]


def _in_mm(shape, mm: float):
    if mm == 1.0:
        return shape
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Pnt, gp_Trsf

    t = gp_Trsf()
    t.SetScale(gp_Pnt(0, 0, 0), mm)
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


class _Metal:
    """One body: how far its skin is from a point, along a direction and against it."""

    def __init__(self, solid):
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

        from meshpipeline.cad import midsurface as ms

        self.lo, self.hi = ms._box(solid)
        self.size = float(np.linalg.norm(self.hi - self.lo))
        self.tol = 1e-7 * self.size
        self.ray = IntCurvesFace_ShapeIntersector()
        self.ray.Load(solid, self.tol)
        self.solid = ms._Solid(solid, self.tol)
        self.shape = solid

    def off(self, p: np.ndarray) -> float:
        """How far p is from the metal's skin."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.gp import gp_Pnt
        return float(BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, p))).Vertex(), self.shape).Value())

    def wall(self, p: np.ndarray, n: np.ndarray) -> tuple[float, float] | None:
        """(the metal ahead of p along n, behind it); None when p is not in the metal."""
        if (p < self.lo).any() or (p > self.hi).any() or not self.solid.strictly_inside(p):
            return None
        got = self.skin(p, n)
        return (got[0][0], got[1][0]) if got else None

    def skin(self, p: np.ndarray, n: np.ndarray) -> tuple[tuple[float, Any], tuple[float, Any]] | None:
        """((how far, the face) ahead of p along n, the same behind it)."""
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

        self.ray.Perform(gp_Lin(gp_Pnt(*map(float, p)), gp_Dir(*map(float, n))), -self.size, self.size)
        w = [(self.ray.WParameter(i), i) for i in range(1, self.ray.NbPnt() + 1)]
        ahead, behind = [(v, i) for v, i in w if v > self.tol], [(-v, i) for v, i in w if v < -self.tol]
        if not (ahead and behind):
            return None
        return tuple((v, self.ray.Face(i)) for v, i in (min(ahead), min(behind)))  # type: ignore[return-value]


def _across(xyz: np.ndarray, tris: np.ndarray, quads: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """(the middle, the direction across the surface) of every element."""
    return [(xyz[e].mean(axis=0), np.cross(xyz[e[2]] - xyz[e[0]], xyz[e[-1]] - xyz[e[1]]) if len(e) == 4
             else np.cross(xyz[e[1]] - xyz[e[0]], xyz[e[2]] - xyz[e[0]])) for c in (quads, tris) for e in c]


def _skin_of(xyz: np.ndarray, tris: np.ndarray, quads: np.ndarray, metal: _Metal, wall: float) -> list:
    """The CAD faces a surface of elements stands between: each element's own two, where the metal is this wall."""
    out = []
    for p, n in _across(xyz, tris, quads):
        got = metal.skin(p, n / np.linalg.norm(n)) if np.linalg.norm(n) > 0 else None
        if got is not None and abs(got[0][0] + got[1][0] - wall) <= OFF_MIDDLE * wall:
            out += [got[0][1], got[1][1]]
    return out


def _wall_of(xyz: np.ndarray, tris: np.ndarray, quads: np.ndarray, metal: list[_Metal]) -> tuple[int, float] | str:
    """(the body one surface of elements lies in, its wall), measured at elements spread over it."""
    rows = _across(xyz, tris, quads)
    rows = [rows[int(i)] for i in np.unique(np.linspace(0, len(rows) - 1, min(MEASURED, len(rows))).astype(int))]
    best: tuple[int, list] = (0, [])
    for k, m in enumerate(metal):
        got = [g for p, n in rows if np.linalg.norm(n) > 0 and (g := m.wall(p, n / np.linalg.norm(n))) is not None]
        if len(got) > len(best[1]):
            best = (k, got)
    k, got = best
    if len(got) < (1.0 - SPOT.AREA) * len(rows):
        out = [p for p, n in rows if not np.linalg.norm(n) > 0 or metal[k].wall(p, n / np.linalg.norm(n)) is None]
        far = sorted(((metal[k].off(p), p) for p in out), key=lambda x: -x[0])
        return (f"{len(rows) - len(got)} of {len(rows)} elements looked at are not inside the metal: the middle of one near "
                + ", one near ".join(f"({', '.join(f'{x:.4g}' for x in p)}) mm is {d:.3g} mm from its skin" for d, p in far[:PLACES.few(len(far))]))
    ahead, behind = np.array(got).T
    wall = float(np.median(ahead + behind))
    # (where another wall meets this one the metal runs on past it: those elements say nothing of its middle)
    own = np.abs(ahead + behind - wall) <= OFF_MIDDLE * wall
    off = float(np.median(np.abs(ahead - behind)[own])) / 2.0
    if off > OFF_MIDDLE * wall:
        return f"it lies {off:.3g} mm off the middle of its {wall:.3g} mm wall"
    return k, wall


# ------------------------------------------------------------------------------------------------- walls that do not meet
def between(folder: Path, spot: dict[str, Any], a: dict[str, Any], part: Path | None) -> dict[str, Any]:
    """The walls of the mid-surface in `folder` closed by the surfaces Opus's own script draws between them, and sewn in
    (cad/shell_connect.add: what is taken, and why not). `part`: the CAD part, whose metal they must lie in."""
    from OCP.BRepTools import BRepTools

    from meshpipeline.cad import midsurface as ms
    from meshpipeline.cad import shell_connect as SC
    from meshpipeline.sandbox import picture_jail as JAIL

    mm = float(spot["mm_per_unit"])
    whole = SPOT._read(part) if part is not None else None
    with tempfile.TemporaryDirectory(prefix="shell_spot_") as tmp:
        d = Path(tmp)
        BRepTools.Write_s(_in_mm(SPOT._read(Path(folder) / ms.SURFACE_FILE), mm), str(d / "surface.brep"))
        if whole is not None:
            BRepTools.Write_s(_in_mm(whole, mm), str(d / "part.brep"))
        run = JAIL.run_between(str(a["code"]), (d / "surface.brep").read_bytes(), SC.names(folder, mm), d / "drawn.brep",
                               part=(d / "part.brep").read_bytes() if whole is not None else None)
        if not run.ok:
            return {"joined": 0, "added": [], "why": run.why()}
        drawn = ms._faces(_in_mm(SPOT._read(d / "drawn.brep"), 1.0 / mm))
    return SC.add(folder, drawn, mm, _solids(whole) if whole is not None else None)
