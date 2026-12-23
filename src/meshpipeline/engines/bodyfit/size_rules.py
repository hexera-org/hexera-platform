# Responsibility: Which rule set the wall's cell size at each place, read off the wall as meshed: the sharp and thin edges' cells, the short edges, the curvature, the sizes asked, an inside flow's passages, else the wall cell itself. And whether a wall came out as an earlier build's did.
# Boundaries: numpy, and gmsh handed in by the wall stage with its mesh in the model; it meshes nothing and writes no file.
# Collaborates with: edge_sizing.py, bend_sizing.py and mark_sizing.py (the rules' own sizes), bodyfit_mesh.py and internal_mesh.py (the wall stages that record it), runner.py and internal_run.py (a rebuild that gives the same mesh stops here), engineer/routes/built_sizes.py (what Opus is told).
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from pathlib import Path

import numpy as np

from meshpipeline.engines.cell_size import middle, on_surface

logger = logging.getLogger(__name__)

#: a size holds when the cells built are this near it
SIZE_TOLERANCE = 0.25
#: the wall's triangles read, evenly over it: enough for shares of a per cent, at seconds on any wall
MOST_READ = 40_000
#: the wall's triangles read, each with the size wanted there and the rule that wanted it: beside the wall stage's record
KEPT = "wall_rules.npz"
#: a face's cells are an earlier build's when their size moved by less than this
SAME_SIZE = 0.05
#: the spec's keys for it: the finished builds this one is compared with, and the record of a build stopped as the same
BEFORE, SAME_AS = "built_before", "same_as"
#: the settings that act through the wall's cells alone: with the same wall they change nothing after it
ON_THE_WALL = ("curvature_points", "sharp_edges", "thin_edges", "edge_scale", "marks", "wall_why", "curve_triangles",
               "estimated_cells", "planner_estimated_cells", "estimate_parts", "region_cells", BEFORE)
#: the commands that set them (engineer/controls): what they ask is read from the plan and the wall
SIZE_OPS = ("size", "graded_size", "expression_size", "count_target", "auto_refinement", "mesh_faces_as_one")


def _on_curves(gmsh, size_of: Mapping[int, float]) -> list[tuple[float, np.ndarray]]:
    """The mesh nodes on these curves with the cells they hold there: a curve's size asked, or less where the curve is so
    short that gmsh's fewest cells on a curve are finer."""
    fewest = max(gmsh.option.getNumber("Mesh.MinimumCurvePoints"), 1.0)
    size, at = [], []
    for c, want in size_of.items():
        q = np.asarray(gmsh.model.mesh.getNodes(1, int(c), True)[1], float).reshape(-1, 3)
        if len(q):
            size.append(np.full(len(q), min(float(want), float(gmsh.model.occ.getMass(1, int(c))) / fewest)))
            at.append(q)
    return _steps(np.concatenate(size), np.vstack(at)) if at else []


def _steps(size: np.ndarray, xyz: np.ndarray) -> list[tuple[float, np.ndarray]]:
    """Places grouped by size in steps of a half octave (the size of a step: its smallest)."""
    k = np.floor(2.0 * np.log2(np.maximum(size, 1e-12)))
    return [(float(size[k == v].min()), xyz[k == v]) for v in np.unique(k)]


def _bend(gmsh, dim: int, tag: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(node tags, places, curvature) of one curve or face."""
    t, xyz, par = gmsh.model.mesh.getNodes(dim, int(tag), True, True)
    par = np.asarray(par, float)
    k = np.abs(np.asarray(gmsh.model.getCurvature(dim, int(tag), par), float)) if len(par) else np.zeros(0)
    return np.asarray(t, np.int64), np.asarray(xyz, float).reshape(-1, 3), k


def beside(gmsh, per: Mapping[int, np.ndarray], X: np.ndarray, own, faces: set[int], curves: set[int]) -> list[tuple[str, float, np.ndarray]]:
    """THE FINER PLACES THE STAGE'S OWN RULES WANT beside what was sized by name (`faces`, `curves`), as (rule, size, places):
    the sharp and thin edges still theirs (own.rows), the edges shorter than the wall cell, the curved edges and faces, and
    inside a part its passages. What was sized by name is no rule's: mark_sizing.Sizer grows it from these."""
    from meshpipeline.engines.bodyfit import bend_sizing as BNS
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    h, out = float(own.h_mm), []
    cells = ES.edge_cells(own.rows, h=h, floor=own.floor, local=own.local, scale=own.scale)
    for what, on in (("sharp_edges", False), ("thin_edges", True)):
        out += [(what, *g) for g in _on_curves(gmsh, {int(r["curve"]): he for r, he, hc in cells
                                                      if ES.thin(r, hc, own.floor, own.scale) is on})]
    out += [("short_edges", *g) for g in _on_curves(gmsh, {r["curve"]: float(r["size"]) for r in
                                                           ES.short_curve_rows(gmsh, h=h, floor=own.floor)
                                                           if int(r["curve"]) not in curves})]
    rest = [int(s) for s in per if int(s) not in faces and len(per[s])]
    if own.points > 0:
        size, at = ([x] for x in BNS.held(but=faces))           # (the bends inside the faces: bend_sizing)
        for dim, tag in [(1, c) for _d, c in gmsh.model.getEntities(1) if c not in curves] + [(2, s) for s in rest]:
            try:
                _t, xyz, k = _bend(gmsh, dim, tag)
            except Exception:  # noqa: BLE001 - what has no bend of its own asks nothing
                logger.debug("%s %s: no bend read", "face" if dim == 2 else "curve", tag, exc_info=True)
                continue
            want = 2.0 * np.pi / np.maximum(k, 1e-12) / own.points
            live = want < h if len(k) == len(xyz) else np.zeros(len(xyz), bool)
            size.append(np.maximum(want[live] if live.any() else np.zeros(0), own.floor))
            at.append(xyz[live])
        if sum(map(len, size)):
            out += [("curvature", *g) for g in _steps(np.concatenate(size), np.vstack(at))]
    if own.law is not None and rest:
        P = X[np.unique(np.vstack([per[s] for s in rest]))]
        want = np.asarray(own.law(P), float)
        if (want < h).any():
            out += [("passages", *g) for g in _steps(want[want < h], P[want < h])]
    return out


def read(gmsh, per: Mapping[int, np.ndarray], X: np.ndarray, rec: Mapping, *, h_mm: float, points: int, floor: float,
         rate: float, own=None, marks: list[dict] | None = None, held=None) -> dict | None:
    """The wall's triangles (an even sample), each with its place, the size built, the size wanted there and the rule
    that wanted it. `own(places)`: an inside flow's own size at each place (its passages'); else the wall cell `h_mm`.
    `held`: the sizer of the faces and edges sized by name (mark_sizing.Sizer): no rule of ours wants anything on those."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines.bodyfit import bend_sizing as BNS
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    try:
        T = np.vstack([t for t in per.values() if len(t)])
        S = np.concatenate([np.full(len(t), s) for s, t in per.items() if len(t)])
        pick = np.unique(np.linspace(0, len(T) - 1, min(len(T), MOST_READ)).astype(np.int64))
        for m in marks or []:                               # (a small asked face is read whole)
            its = np.flatnonzero(np.isin(S, list(m.get("surfaces") or ())))
            pick = np.union1d(pick, its[np.unique(np.linspace(0, len(its) - 1, min(len(its), MOST_READ // 10)).astype(np.int64))]
                              if len(its) else its)
        T, S = T[pick], S[pick]
        p = X[T]
        C = p.mean(axis=1)
        built = np.linalg.norm(p - np.roll(p, 1, axis=1), axis=2).mean(axis=1)
        area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        names, want = ["wall"], [np.full(len(C), float(h_mm))]

        def grown(what: str, groups) -> None:
            # (back to the wall cell as the stage's own fields grow: at `rate` past one cell, and from every curve's
            # cells over edge_sizing.grade_field's reach)
            w = np.full(len(C), np.inf)
            for size, at in groups:
                if len(at) and size < float(h_mm):
                    d = cKDTree(at).query(C)[0]
                    slow = rate * (float(h_mm) - size) / max(float(h_mm) - floor, 1e-12)
                    w = np.minimum(w, np.minimum(size + rate * np.maximum(d - size, 0.0), size + slow * d))
            names.append(what)
            want.append(w)
        groups = (rec.get("edges") or {}).get("groups") or []
        for what, thin in (("sharp_edges", False), ("thin_edges", True)):
            grown(what, _on_curves(gmsh, {c: float(g["edge_cell"]) for g in groups for c in g.get("on") or []
                                          if (c in (g.get("thin") or [])) is thin}))
        grown("short_edges", _on_curves(gmsh, {r["curve"]: float(r["size"]) for r in
                                               ES.short_curve_rows(gmsh, h=h_mm, floor=floor)}))
        if points > 0:
            round_ = np.full(len(C), np.inf)
            size, at = [], []
            for _d, c in gmsh.model.getEntities(1):
                if held is not None and (1, int(c)) in held.held:
                    continue
                try:
                    _t, xyz, k = _bend(gmsh, 1, c)
                except Exception:  # noqa: BLE001 - a curve with no bend of its own asks nothing
                    logger.debug("curve %s: no bend read", c, exc_info=True)
                    continue
                s = 2.0 * np.pi / np.maximum(k, 1e-12) / points
                live = s < float(h_mm)
                size.append(np.maximum(s[live], floor))
                at.append(xyz[live])
            for s in np.unique(S):
                try:
                    tags, _xyz, k = _bend(gmsh, 2, s)
                except Exception:  # noqa: BLE001 - a face with no bend of its own asks nothing
                    logger.debug("face %s: no bend read", s, exc_info=True)
                    continue
                if len(k) != len(tags):
                    continue
                on = S == s
                bend = np.zeros(len(X))
                bend[tags] = k
                round_[on] = np.maximum(2.0 * np.pi / np.maximum(bend[T[on]].mean(axis=1), 1e-12) / points, floor)
            inside = BNS.held(but=[t for d, t in held.held if d == 2] if held is not None else ())
            size.append(inside[0])
            at.append(inside[1])
            grown("curvature", _steps(np.concatenate(size), np.vstack(at)) if size and sum(map(len, size)) else [])
            want[-1] = np.minimum(want[-1], round_)
        for m in marks or []:
            if m.get("target_mm"):
                pts = np.asarray(m["pts_mm"], float) if m.get("line_m") else \
                    X[np.unique(np.vstack([per[s] for s in m.get("surfaces") or () if s in per] or [np.zeros((0, 3), np.int64)]))]
                grown(f"asked:{m.get('id')}", [(float(m["target_mm"]), pts)])
        if own is not None:
            names.append("passages")
            want.append(np.asarray(own(C), float))
        _as_held(gmsh, held, names, want, C, S)
    except Exception:  # noqa: BLE001 - then no rule is named
        logger.warning("which rule set the wall's sizes was not read", exc_info=True)
        return None
    W = np.vstack(want)
    return {"names": names, "rule": W.argmin(axis=0), "want": W.min(axis=0), "built": built, "area": area, "C": C, "S": S,
            "h": float(h_mm), "reach": max(float(h_mm) - floor, 0.0) / max(rate, 1e-9)}


def _as_held(gmsh, held, names: list[str], want: list[np.ndarray], C: np.ndarray, S: np.ndarray) -> None:
    """On the faces sized by name each place wants that size, or what grows into it from the finer places beside it, as the
    wall was sized (mark_sizing.Sizer), or the whole cells its own edges took."""
    from scipy.spatial import cKDTree
    if held is None:
        return
    for face in {int(s) for s in np.unique(S)} & {t for d, t in held.held if d == 2}:
        on, (size, own) = S == face, held.held[(2, face)]
        for w in want:
            w[on] = np.inf
        rows = [(own, np.full(int(on.sum()), size)), *held.grown(C[on], near=True)]
        for _d, c in gmsh.model.getBoundary([(2, face)], combined=False, oriented=False):
            line = np.asarray(gmsh.model.mesh.getElementsByType(1, abs(int(c)))[1], np.int64).reshape(-1, 2)
            # (an edge with no more cells than it needs at the size asked: finer ones are some rule's or some other ask's)
            if len(line) and len(line) <= np.ceil(float(gmsh.model.occ.getMass(1, abs(int(c)))) / size - 1e-6):
                P = np.asarray([gmsh.model.mesh.getNode(int(t))[0] for t in line.ravel()], float).reshape(-1, 2, 3)
                rows.append(("whole_cells", float(np.linalg.norm(P[:, 0] - P[:, 1], axis=1).mean())
                             + held.rate * np.maximum(cKDTree(P.reshape(-1, 3)).query(C[on])[0] - size, 0.0)))
        # (the edges' own cells are asked last: a rule or a size beside that made them as fine is the one named)
        for what, got in rows:
            if what not in names:
                names.append(what)
                want.append(np.full(len(C), np.inf))
            w = want[names.index(what)]
            w[on] = np.minimum(w[on], np.where(got < np.min([v[on] for v in want], axis=0), got, np.inf) if what == "whole_cells" else got)


def finer(got: Mapping | None, *, asked: float | None = None, where: np.ndarray | None = None) -> dict | None:
    """Where the cells came out finer than `asked` (the wall cell when None) and by which rule: {asked_mm, built_mm (the
    middle size), finer_pct (of the area), by: [{what, area_pct, built_mm, least_mm, at_mm}], largest share first}. A
    place no rule's size explains is "none". `where`: these triangles only."""
    if got is None:
        return None
    on = np.ones(len(got["built"]), bool) if where is None else np.asarray(where, bool)
    if not on.any():
        return None
    ask = float(asked or got["h"])
    b, a = got["built"][on], got["area"][on]
    # (a rule explains a place's cells when its size there is the size built, or nearer it by ratio than the ask is)
    want = got["want"][on]
    rule = np.where((want < ask) & (want <= np.maximum(np.sqrt(b * ask), b / (1.0 - SIZE_TOLERANCE))), got["rule"][on], -1)
    low = b < (1.0 - SIZE_TOLERANCE) * ask
    names = got["names"]
    if ask <= got["h"]:
        rule[rule == names.index("wall")] = -1
    # (cells on their way back to the wall's from a rule's own: that rule's, within the reach the stage grows them back over)
    src, left = np.flatnonzero(low & (rule >= 0)), np.flatnonzero(low & (rule < 0))
    if len(src) and len(left):
        from scipy.spatial import cKDTree
        d, k = cKDTree(got["C"][on][src]).query(got["C"][on][left])
        back = (d <= got["reach"]) & (b[left] >= (1.0 - SIZE_TOLERANCE) * b[src[k]])
        rule[left[back]] = rule[src[k[back]]]
    by = []
    for r in np.unique(rule[low]):
        what = names[r] if r >= 0 else "none"
        mine = low & (rule == r)
        k = np.flatnonzero(mine)[int(b[mine].argmin())]
        by.append({"what": what, "area_pct": round(100.0 * float(a[mine].sum() / a.sum()), 1),
                   "built_mm": round(middle(b[mine], a[mine]), 4), "least_mm": round(float(b[mine].min()), 4),
                   "at_mm": [round(float(v), 3) for v in got["C"][on][k]]})
    # (the rule that wants less than the ask over most of the place, however little less)
    less = np.bincount(got["rule"][on][want < ask], a[want < ask], len(names))
    held = {"held_by": names[int(less.argmax())]} if less.max() > 0.5 * a.sum() and names[int(less.argmax())] != "wall" else {}
    return {"asked_mm": round(ask, 4), "built_mm": round(middle(b, a), 4), **held,
            "finer_pct": round(100.0 * float(a[low].sum() / a.sum()), 1), "by": sorted(by, key=lambda x: -x["area_pct"])}


def record(gmsh, per: Mapping[int, np.ndarray], X: np.ndarray, rec: dict, *, h_mm: float, points: int, floor: float,
           rate: float, own=None, marked: list[dict] | None = None, case: Path | None = None, held=None) -> None:
    """On the wall stage's record: each face's cells (`by_face`), where the wall came out finer than its cell and by
    which rule (`sizes`), and the same on each size asked (its row in `marks`: `finer_by`). In `case` the triangles
    themselves (KEPT), so a size asked of the wall is measured where no rule wanted a finer one (engineer/asked_places)."""
    rec["by_face"] = by_face(per, X)
    got = read(gmsh, per, X, rec, h_mm=h_mm, points=points, floor=floor, rate=rate, own=own, marks=marked, held=held)
    if got is None:
        return
    rec["sizes"] = finer(got)
    if case is not None:
        np.savez_compressed(Path(case) / KEPT, C=got["C"].astype(np.float32), want=got["want"].astype(np.float32),
                            rule=got["rule"].astype(np.int16), names=np.array(got["names"]))
    for m, row in zip(marked or [], rec.get("marks") or [], strict=False):
        on = np.isin(got["S"], [int(s) for s in m.get("surfaces") or ()])
        if m.get("line_m") and len(m.get("pts_mm", ())) and m.get("target_mm"):
            from scipy.spatial import cKDTree
            on &= cKDTree(np.asarray(m["pts_mm"], float)).query(got["C"])[0] <= float(m["target_mm"])
        said = finer(got, asked=m.get("target_mm"), where=on) if m.get("target_mm") else None
        if said:
            row["finer_by"] = said["by"]
            if said.get("held_by"):
                row["held_by"] = said["held_by"]


def by_face(per: Mapping[int, np.ndarray], X: np.ndarray) -> dict[str, list[float]]:
    """{face: [its triangles, its size in mm]}, what a later build's wall is compared with."""
    out = {}
    for s, t in per.items():
        if len(t):
            out[str(int(s))] = [int(len(t)), float(f"{on_surface(X, t):.5g}")]
    return out


def rest_of(plan: Mapping, controls: list[dict] | None = None) -> str:
    """One word for everything a build is asked but what acts through the wall's cells alone."""
    asked = [{k: v for k, v in c.items() if k not in ("id", "note", "sources")} for c in controls or []
             if c.get("op") not in SIZE_OPS]
    return hashlib.sha256(json.dumps([{k: v for k, v in plan.items() if k not in ON_THE_WALL}, asked], sort_keys=True,
                                     default=str).encode()).hexdigest()


def finished(out: Path, plan: Mapping, controls: list[dict] | None) -> list[dict]:
    """The run's finished builds that were asked the same past the wall's cells as the build in `out`, with the cells on
    each face of their walls: [{build, by_face}]."""
    want, rows = rest_of(plan, controls), []
    for b in sorted(p for p in Path(out).parent.iterdir() if p.is_dir() and p != Path(out)):
        try:
            res, job, its = (json.loads((b / f).read_text(encoding="utf-8")) for f in ("result.json", "job.json", "plan.json"))
            wall = json.loads((b / "case" / ("bodyfit_isurface.json" if its.get("flow") == "internal" else
                                             "bodyfit_surface.json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if res.get("ok") and not res.get("reworked") and wall.get("by_face") and rest_of(its, job.get("controls")) == want:
            rows.append({"build": b.name, "by_face": wall["by_face"]})
    return rows


def same(spec: Mapping, surface: Mapping | None) -> dict | None:
    """The finished build (`finished`) whose wall came out as the one just made: no face's cells moved by SAME_SIZE. Its
    mesh would come out the same too. None when something moved."""
    now = (surface or {}).get("by_face") or {}
    for b in spec.get(BEFORE) or [] if now else []:
        was = b.get("by_face") or {}
        if set(now) == set(was) and all(
                (abs((now[f][0] / max(was[f][0], 1)) ** 0.5 - 1.0) < SAME_SIZE or abs(now[f][0] - was[f][0]) <= 2)
                and abs(now[f][1] / max(was[f][1], 1e-12) - 1.0) < SAME_SIZE for f in now):
            return {"build": b.get("build"), "triangles": int(sum(v[0] for v in now.values())),
                    "triangles_before": int(sum(v[0] for v in was.values()))}
    return None


__all__ = ["BEFORE", "KEPT", "SAME_AS", "SAME_SIZE", "SIZE_TOLERANCE", "beside", "finer", "finished", "read", "record", "same"]
