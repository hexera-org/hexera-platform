# Responsibility: Join two walls of a mid-surface that do not meet, where Opus says so: name each open edge with the walls
# near it (gaps), and close the ones asked for with a strip from the open edge to the wall it stops short of (connect).
# Boundaries: which walls to join is Opus's (engines/shell_spot); nothing is read from the part again - it works on the
# mid-surface and the record cad/midsurface wrote, and writes both back only when the surface is more closed than before.
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

#: walls told to Opus beside each open edge, nearest first
NEAR_WALLS = 3
#: points along an open edge to begin with; doubled until the line drawn on the other wall lies on it between them too
POINTS, POINTS_MOST = 17, 513


class _Surface:
    """The mid-surface as written: its faces, the wall each belongs to, and its open edges."""

    def __init__(self, folder: Path, mm_per_unit: float = 1.0):
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.TopoDS import TopoDS_Shape

        from meshpipeline.cad import midsurface as ms

        self.folder = Path(folder)
        self.record = json.loads((self.folder / ms.RECORD_FILE).read_text())
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, str(self.folder / ms.SURFACE_FILE), BRep_Builder()):
            raise ValueError("the mid-surface could not be read back")
        self.faces = ms._faces(shape)
        self.owner = [str(x) for x in self.record["surface_faces"]]
        if len(self.faces) != len(self.owner):
            raise ValueError("the mid-surface and its record do not match")
        self.mids = {m["id"]: m for m in self.record["mids"]}
        self.mm = float(mm_per_unit)          # (the record is in mm, the surface in the file's own unit)

    def body_of(self, wall: str) -> str:
        return str(self.mids[wall]["body"])

    def of(self, wall: str) -> list:
        return [f for f, o in zip(self.faces, self.owner, strict=True) if o == wall]


def _open_edges(faces: list, points: list, tol: float) -> list[tuple[object, int]]:
    """(edge, face index) of every edge only one face has and one of `points` lies on."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from meshpipeline.cad import midsurface as ms

    seen = TopTools_IndexedMapOfShape()
    holders: dict[int, list[int]] = {}
    for i, f in enumerate(faces):
        em = ms._map(f, TopAbs_EDGE)
        for k in range(1, em.Extent() + 1):
            holders.setdefault(seen.Add(em.FindKey(k)), []).append(i)
    out = []
    for k, on in sorted(holders.items()):
        e = TopoDS.Edge_s(seen.FindKey(k))
        if len(on) != 1 or BRep_Tool.Degenerated_s(e) or ms._inside_edge(e, faces[on[0]]):
            continue
        if points is None or any(ms._dist(ms._vertex(p), e) <= tol for p in points):
            out.append((e, on[0]))
    return out


def _tol(s: _Surface, body: str) -> float:
    from meshpipeline.cad import midsurface as ms

    walls = [float(m["thickness_mm"]) for m in s.mids.values() if str(m["body"]) == body and m["id"] in s.owner]
    return ms.SEW_SHARE * min(walls) / s.mm


def gaps(folder: Path | str, mm_per_unit: float = 1.0) -> list[dict]:
    """Every open edge of the mid-surface in `folder`, those of one wall facing the same walls told as one: the wall,
    where, how long, and the nearest walls with how far they are ([] when every wall meets its neighbours)."""
    from meshpipeline.cad import midsurface as ms

    s = _Surface(Path(folder), mm_per_unit)
    by: dict[tuple, dict] = {}
    for row in s.record.get("sewn") or []:
        if not row.get("open_edges"):
            continue
        body = str(row["body"])
        tol = _tol(s, body)
        points = [np.asarray(p, float) / s.mm for p in row.get("open_at_mm") or []]
        walls = [w for w in dict.fromkeys(s.owner) if s.body_of(w) == body]
        shape = {w: ms._compound(s.of(w)) for w in walls}
        box = {w: ms._box(shape[w]) for w in walls}
        for e, k in _open_edges(s.faces, points, 10.0 * tol):
            mine = s.owner[k]
            P = ms._edge_points(e, 4)
            read: list[tuple[float, float, str]] = []
            for w in walls:
                if w == mine:
                    continue
                if len(read) >= NEAR_WALLS:
                    far = sorted(r[0] for r in read)[NEAR_WALLS - 1]
                    if not any(ms._near_box(p, box[w], far) for p in P):
                        continue
                d = [ms._dist(ms._vertex(p), shape[w]) for p in P]
                read.append((max(d), min(d), w))
            read.sort()
            near = read[:NEAR_WALLS]
            g = by.setdefault((mine, near[0][2] if near else ""), {
                "wall": mine, "wall_mm": s.mids[mine]["thickness_mm"], "body": body, "edges": 0, "length_mm": 0.0,
                "at_mm": [], "near": {}})
            g["edges"] += 1
            g["length_mm"] = round(g["length_mm"] + ms._length(e) * s.mm, 3)
            g["at_mm"].append([round(float(v) * s.mm, 3) for v in P[len(P) // 2]])
            for hi, lo, w in near:
                n = g["near"].setdefault(w, {"wall": w, "wall_mm": s.mids[w]["thickness_mm"], "gap_mm": [lo, hi]})
                n["gap_mm"] = [min(n["gap_mm"][0], lo), max(n["gap_mm"][1], hi)]
    out = []
    for g in by.values():
        nearest = sorted(g["near"].values(), key=lambda n: n["gap_mm"][1])[:NEAR_WALLS]
        for n in nearest:
            n["gap_mm"] = [round(v * s.mm, 4) for v in n["gap_mm"]]
        out.append({**g, "near": nearest})
    return out


def _strip(edge, t0: float, t1: float, wall, tol: float):
    """The ruled face from `edge` between its parameters t0 and t1 to the line of nearest points on `wall`; None when
    that line cannot be drawn within `tol` of the wall."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepFill import BRepFill

    from meshpipeline.cad import midsurface as ms

    curve = BRep_Tool.Curve_s(edge, 0.0, 1.0)
    n = POINTS
    while n <= POINTS_MOST:
        ts = np.linspace(t0, t1, n)
        feet = [_foot(curve.Value(float(t)), wall) for t in ts]
        line = _through(feet, ts)
        if line is None:
            return None
        between = 0.5 * (ts[:-1] + ts[1:])
        off = max(ms._dist(ms._vertex(_xyz(line.Value(float(t)))), wall) for t in between)
        if off <= tol:
            break
        n = 2 * n - 1
    else:
        return None
    a = BRepBuilderAPI_MakeEdge(curve, float(t0), float(t1)).Edge()
    b = BRepBuilderAPI_MakeEdge(line, float(t0), float(t1)).Edge()
    face = BRepFill.Face_s(a, b)
    return None if face.IsNull() else face


def _xyz(p) -> tuple[float, float, float]:
    return p.X(), p.Y(), p.Z()


def _foot(p, wall) -> np.ndarray:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    from meshpipeline.cad.midsurface import _vertex

    d = BRepExtrema_DistShapeShape(_vertex(_xyz(p)), wall)
    return np.array(_xyz(d.PointOnShape2(1)))


def _through(points: list, ts):
    """The B-spline through `points` at the parameters `ts`."""
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.gp import gp_Pnt
    from OCP.TColgp import TColgp_HArray1OfPnt
    from OCP.TColStd import TColStd_HArray1OfReal

    n = len(points)
    P, T = TColgp_HArray1OfPnt(1, n), TColStd_HArray1OfReal(1, n)
    for i, (p, t) in enumerate(zip(points, ts, strict=True), start=1):
        P.SetValue(i, gp_Pnt(*map(float, p)))
        T.SetValue(i, float(t))
    if any(np.linalg.norm(a - b) <= 1e-9 for a, b in zip(points[:-1], points[1:], strict=True)):
        return None
    fit = GeomAPI_Interpolate(P, T, False, 1e-9)
    fit.Perform()
    return fit.Curve() if fit.IsDone() else None


def _stretches(edge, wall, tol: float) -> list[tuple[float, float]]:
    """The parts of an open edge that stand off `wall` by more than `tol`, as parameter ranges; an edge closed on
    itself in two halves (a strip closed on itself would have a seam nothing sews)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    from meshpipeline.cad import midsurface as ms

    c = BRepAdaptor_Curve(edge)
    ts = np.linspace(c.FirstParameter(), c.LastParameter(), POINTS)
    off = [ms._dist(ms._vertex(_xyz(c.Value(float(t)))), wall) > tol for t in ts]
    runs, at = [], None
    for i, far in enumerate(off):
        if far and at is None:
            at = max(i - 1, 0)
        if at is not None and (not far or i == len(off) - 1):
            runs.append((float(ts[at]), float(ts[i])))
            at = None
    if BRep_Tool.IsClosed_s(edge) and len(runs) == 1 and all(off):
        mid = 0.5 * (runs[0][0] + runs[0][1])
        runs = [(runs[0][0], mid), (mid, runs[0][1])]
    return runs


def connect(folder: Path | str, walls: list[list[str]], mm_per_unit: float = 1.0) -> dict:
    """The open edges of each pair of walls joined: from the first wall's open edges to the second, and the other way
    where some are still open. {"joined": edges closed, "open_edges": left, "why": ""}; the files are written only when
    the surface is more closed than it was, and "why" says what stopped it otherwise."""
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad import midsurface as ms

    s = _Surface(Path(folder), mm_per_unit)
    known = set(s.owner)
    lost = sorted({w for pair in walls for w in pair} - known)
    if lost:
        return {"joined": 0, "why": f"no such wall in the mid-surface: {', '.join(lost)}"}
    if any(s.body_of(a) != s.body_of(b) for a, b in walls):
        return {"joined": 0, "why": "walls of two separate parts cannot be made one surface"}
    asked = [tuple(p) for p in walls] + [tuple(p[::-1]) for p in walls]
    joined, whys = 0, []
    for body in dict.fromkeys(s.body_of(a) for a, _b in walls):
        row = next(r for r in s.record["sewn"] if str(r["body"]) == body)
        tol = _tol(s, body)
        limit = ms.JOIN_TOL_WALLS * min(float(s.mids[w]["thickness_mm"]) for w in known if s.body_of(w) == body) / s.mm
        points = [np.asarray(p, float) / s.mm for p in row.get("open_at_mm") or []]
        for a, b in asked:
            if s.body_of(a) != body or not points:
                continue
            other = ms._compound(s.of(b))
            strips = []
            opened = _open_edges(s.faces, points, 10.0 * tol)
            for e, k in opened:
                if s.owner[k] != a:
                    continue
                for t0, t1 in _stretches(e, other, 10.0 * tol):
                    try:
                        f = _strip(e, t0, t1, other, 0.25 * tol)
                    except Exception as exc:  # noqa: BLE001 - this edge stays open, the others are still joined
                        logger.info("shell: no strip from %s to %s (%s)", a, b, exc)
                        f = None
                    if f is not None and ms._area(f) > 0:
                        strips.append(f)
            if not strips:
                continue
            here = [i for i, o in enumerate(s.owner) if s.body_of(o) == body]
            try:
                _shape, images = ms.sew([s.faces[i] for i in here] + strips, tol)
            except ValueError as exc:
                whys.append(f"{a} to {b}: {exc}")
                continue
            faces = [(TopoDS.Face_s(f), o) for o, im in zip([s.owner[i] for i in here] + [a] * len(strips), images,
                                                            strict=True) for f in im]
            only = [f for f, _o in faces]
            left = _still_open(only, points, tol)
            worst = max(ms._max_tol(f) for f in only)
            if worst > limit or len(left) >= len(points) or ms.unsound_faces([only]):
                whys.append(f"{a} to {b}: the strip did not close it"
                            + (f" (it needs a tolerance of {worst * s.mm:.3g} mm)" if worst > limit else ""))
                continue
            joined += len(points) - len(left)
            points = left
            rest = [(f, o) for f, o in zip(s.faces, s.owner, strict=True) if s.body_of(o) != body]
            # (a body's faces stay together and in their place in the list)
            first = min(here)
            before = [(s.faces[i], s.owner[i]) for i in range(first) if i not in set(here)]
            both = before + faces + rest[len(before):]
            s.faces, s.owner = [f for f, _o in both], [o for _f, o in both]
            s.mids[a].setdefault("extended", []).append(
                {"to": b, "area_mm2": ms._r(sum(ms._area(f) for f in strips) * s.mm ** 2)})
        row.update(open_edges=len(points), open_at_mm=[[round(float(v) * s.mm, 6) for v in p] for p in points],
                   faces=sum(1 for o in s.owner if s.body_of(o) == body))
    if joined:
        s.record["surface_faces"] = s.owner
        s.record.setdefault("notes", []).append(
            f"{joined} open edge(s) joined where Opus said so ({'; '.join(' to '.join(p) for p in walls)}).")
        if "checks" in s.record:
            s.record["checks"]["connected"] = not any(int(r.get("open_edges") or 0) for r in s.record["sewn"])
        ms._write(s.record, ms._compound(s.faces), s.folder)
    return {"joined": joined, "open_edges": sum(int(r.get("open_edges") or 0) for r in s.record["sewn"]),
            "why": "; ".join(whys)}


def _still_open(faces: list, points: list, tol: float) -> list[np.ndarray]:
    """A point on every edge still open where an old one was (the open sides of a new strip end where the wall it
    carries on ends: they are its border)."""
    from meshpipeline.cad import midsurface as ms

    return [ms._edge_mid(e) for e, _k in _open_edges(faces, points, 10.0 * tol) if ms._length(e) > 10.0 * tol]
