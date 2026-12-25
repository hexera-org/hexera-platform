# Responsibility: A shell mesh by Opus's own hand where nothing stands round the spot to join it to: a surface that is one
# face (alone), and a part whose walls could not be read into a mid-surface at all (from_part).
# Boundaries: asking is engines/shell_spot's; the script runs locked down (sandbox/picture_jail); a mesh is taken only when
# it lies where the face or the middle of the metal is and covers it, else why not is told back to Opus.
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines import shell_spot as SPOT
from meshpipeline.engines.shell_mesh import ShellMesh

logger = logging.getLogger(__name__)

#: elements of one wall whose thickness is measured (spread over it), and the shares of the wall within which their
#: middles must lie on the middle of the metal
MEASURED = 200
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
                        "much for triangles over its edges alone; script can mesh it")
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
    from meshpipeline.cad import midsurface as ms
    from meshpipeline.sandbox import picture_jail as JAIL

    mm = float(spot["mm_per_unit"])
    shape = _in_mm(SPOT._read(part), mm)
    solids = _solids(shape)
    if not solids:
        return "the part has no solid body to measure walls in"
    with tempfile.TemporaryDirectory(prefix="shell_spot_") as tmp:
        d = Path(tmp)
        from OCP.BRepTools import BRepTools
        BRepTools.Write_s(shape, str(d / "part.brep"))
        run = JAIL.run_mesh(str(a["code"]), (d / "part.brep").read_bytes(), d / "mesh.npz", dim=2)
        if not run.ok:
            return f"the script stopped: {run.error}"
        with np.load(d / "mesh.npz", allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    if not np.isfinite(z["xyz"]).all():
        return "the script's mesh holds points that are not numbers"
    at = {int(t): i for i, t in enumerate(z["node_tags"])}
    walls: list[tuple[np.ndarray, np.ndarray]] = []
    by: dict[int, dict[int, list]] = {}
    for i, kind, p, q in z["blocks"]:
        if int(z["entities"][int(i)][0]) != 2:
            continue
        if int(kind) not in (2, 3):
            return "a shell takes 3-node triangles and 4-node quads only"
        k = 3 if int(kind) == 2 else 4
        by.setdefault(int(i), {3: [], 4: []})[k].append(
            np.array([at[int(n)] for n in z["conn"][int(p):int(q)]], dtype=np.int64).reshape(-1, k))
    for per in by.values():
        tq = [np.vstack(per[k]) if per[k] else np.zeros((0, k), np.int64) for k in (3, 4)]
        walls.append((tq[0], tq[1]))
    xyz = z["xyz"].reshape(-1, 3)
    why = _torn(np.vstack([t for t, _q in walls] or [np.zeros((0, 3), np.int64)]),
                np.vstack([q for _t, q in walls] or [np.zeros((0, 4), np.int64)]))
    if why:
        return why
    metal = [_Metal(s) for s in solids]
    mids: list[dict[str, Any]] = []
    metal_mm3 = 0.0
    for n, (t, q) in enumerate(walls, start=1):
        got = _wall_of(xyz, t, q, metal)
        if isinstance(got, str):
            return f"surface {n} of the script's: {got}"
        body, wall = got
        area = float(_areas(xyz, t).sum() + _areas(xyz, q).sum())
        metal_mm3 += area * wall
        mids.append({"id": f"Mid_{n}", "body": f"Part_{body + 1}", "faces": [], "kind": "script",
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
    mesh.notes.append(f"The mid-surface could not be made ({spot['why']}); {a.get('why') or 'it was drawn by hand'}")
    new = {**record, "mids": mids, "surface_faces": [m["id"] for m in mids], "complete": len(held) == len(solids),
           "bodies": [{**b, "verdict": "shell", "why": ""} if b["body"] in held else b for b in record["bodies"]],
           "notes": [mesh.notes[-1]]}
    new.pop("stopped_at", None)
    return mesh, new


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

    def wall(self, p: np.ndarray, n: np.ndarray) -> tuple[float, float] | None:
        """(the metal ahead of p along n, behind it); None when p is not in the metal."""
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

        if (p < self.lo).any() or (p > self.hi).any() or not self.solid.strictly_inside(p):
            return None
        self.ray.Perform(gp_Lin(gp_Pnt(*map(float, p)), gp_Dir(*map(float, n))), -self.size, self.size)
        w = [self.ray.WParameter(i) for i in range(1, self.ray.NbPnt() + 1)]
        ahead, behind = [v for v in w if v > self.tol], [-v for v in w if v < -self.tol]
        return (min(ahead), min(behind)) if ahead and behind else None


def _wall_of(xyz: np.ndarray, tris: np.ndarray, quads: np.ndarray, metal: list[_Metal]) -> tuple[int, float] | str:
    """(the body one surface of elements lies in, its wall), measured at elements spread over it."""
    rows = [(xyz[e].mean(axis=0), np.cross(xyz[e[2]] - xyz[e[0]], xyz[e[-1]] - xyz[e[1]]) if len(e) == 4
             else np.cross(xyz[e[1]] - xyz[e[0]], xyz[e[2]] - xyz[e[0]])) for c in (quads, tris) for e in c]
    rows = [rows[int(i)] for i in np.unique(np.linspace(0, len(rows) - 1, min(MEASURED, len(rows))).astype(int))]
    best: tuple[int, list] = (0, [])
    for k, m in enumerate(metal):
        got = [g for p, n in rows if np.linalg.norm(n) > 0 and (g := m.wall(p, n / np.linalg.norm(n))) is not None]
        if len(got) > len(best[1]):
            best = (k, got)
    k, got = best
    if len(got) < (1.0 - SPOT.AREA) * len(rows):
        return f"{len(rows) - len(got)} of {len(rows)} elements looked at are not inside the metal"
    ahead, behind = np.array(got).T
    wall = float(np.median(ahead + behind))
    # (where another wall meets this one the metal runs on past it: those elements say nothing of its middle)
    own = np.abs(ahead + behind - wall) <= OFF_MIDDLE * wall
    off = float(np.median(np.abs(ahead - behind)[own])) / 2.0
    if off > OFF_MIDDLE * wall:
        return f"it lies {off:.3g} mm off the middle of its {wall:.3g} mm wall"
    return k, wall
