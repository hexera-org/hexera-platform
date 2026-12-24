# Responsibility: A MARK ON A FINISHED SHELL MESH CHANGES THE MESH THERE (VER-shmark1..4): what a mark asks is sized from what the finished mesh really had there, the change run keeps the finished run's plan for everything else, a mark-only change is made on the finished mesh itself (the area round the mark redone, everything else frozen), and every change is told as measured.
# Boundaries: reads the change's marks (written by engines/fea_driver as MARKS_FILE), the finished run's own files (its delivered shell.bdf, shell_run.json, fea_plan.json, kept under mark_measure.PREV_DIR) and the shell route's mid-surface; redoes areas only through engines/gmsh/shell_region_tools.apply_tool. What cannot be made there leaves the finished mesh as it was and is told with the reason: no code meshes the whole sheet again.
# Collaborates with: engines/shell_run (calls prepare / local / facts), engines/shell_places + engines/gmsh/shell_adapter (the rebuild's spot sizes and kept plan), engines/fea_driver (writes the marks, fetches the finished run's files), application/mark_asks (the asks), engines/mark_measure (where the finished mesh is kept).
"""A MARK ON A FINISHED SHELL MESH CHANGES THE MESH THERE, AND NOWHERE ELSE (docs/RULES.md VER-shmark1..VER-shmark4).

Before (dev, 10 Dec, c5): a 3 x 508 x 1219 mm plate, a spot marked beside a hole, "make it finer here". The spot was
turned into its whole CAD faces (the plate and the hole's bore), "finer" halved the plate's PLANNED size (15.4 ->
7.7 mm) over the whole plate, and a face carrying a size asked in a place gave every hole on it that size (8 elements
round where the finished mesh had 24): at the mark 2.4 -> 5.6 mm (coarser), every other hole 24 -> 8 round, the rest
finer, 5,568 -> 8,477 elements - while the screen said everything else stays as it was. And the shell route itself
is not repeatable to the element (the same part, the same inputs: 4,828 then 4,773 elements), so a rebuild can never
keep the rest as it was.

VER-shmark1  A relative ask at a mark ("finer", "a bit finer", "coarser") is resolved against the size MEASURED there on
           the finished mesh (finer half of it, a bit finer 0.7 of it, a lot finer a third, coarser twice it), a typed
           size wins; "finer" never gives a size there coarser than what stood. A spot is sized in its ball, never on
           its whole face, and a hole on a face asked finer keeps its own finer size.
VER-shmark2  A change run keeps the finished run's plan for everything its notes do not mention: each mid-face's size
           and the count it was built to, read from that run's own files.
VER-shmark3  A change whose every note is a mark asking finer, coarser, a size or better shapes
           at a spot, a face or a hole is made ON THE FINISHED MESH: the area round the mark is redone (a spot's ball,
           the hole's zone, the face part), graded out to the kept mesh at most about 1.4 a row, the hole's rim count
           following its size, everything outside frozen; then the thickness, names and files as on any run. A note
           about the whole part, two asks at one mark, several bodies, no finished mesh, or a tool that refuses: the
           rebuild (VER-shmark1/2), said. One bad spot never fails the run.
VER-shmark4  After every change run the facts are measured and kept: the size at each mark before and after, the elements
           changed outside the marked areas, the element count before and after, the size at three other features
           before and after; "everything else stays as it was" may be promised only when the local route will be
           used; the things asked are counted one per mark or note.
VER-shmark8  A mark the local route made is told as made in its row of the asks and in the change's row: the size there
           before -> after, a hole's edge count and rings, and the rest kept - never the shell's "not applied" line
           for a place size, which only the rebuild's places step answers.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines.gmsh import shell_split as SPLIT

logger = logging.getLogger(__name__)

RULE_FACTS = "VER-shmark4"

#: the change's marks, as engines/fea_driver writes them for the shell run (read by `marks_in`)
MARKS_FILE = "shell_marks.json"
#: the sheet as it was made, before it was joined to any solid part and to the last digit (a deck rounds it): what a later
#: change starts from
KEPT_FILE = "sheet_as_made.npz"
BUNDLE = "gmsh_case.tar.gz"
#: VER-shmark1: the steps of a relative ask, as shares of the size measured at the mark
FINER = 0.5
BIT_FINER = 0.7
MUCH_FINER = 1.0 / 3.0
COARSER = 2.0
#: a spot with no radius of its own: about this many of the elements standing there across
SPOT_ELEMENTS = 3.0
#: the transition: at most this growth a row from the new size to the kept mesh (the founder's bar is about 1.5)
GROWTH = 1.4
STEP_MAX = 1.5
#: a step at the edge still taken (said) when the area cannot grow wider to grade it to STEP_MAX
STEP_SOFT = 1.8
#: a free-edge loop counts as a hole when it is at most this share of the part's size across
HOLE_SHARE = 0.25
#: VER-shmark5: a hole asked only finer / coarser (no size typed) may come out this share off the count asked
SHARE_SLACK = 0.25
#: VER-shmark3: the kinds a mark may ask for the local route
#: a face lies under picked points when they fall on it at least this share as often as on the one they fall on most
FACE_SHARE = 0.1
#: a node of the sheet's rim stands on a picked wall within this share of the rim's own spacing
ON_WALL = 0.1
LOCAL_KINDS = ("finer", "coarser", "size", "quality", "script")


# #
# the change's marks
# #

def marks_in(ws) -> dict | None:
    try:
        got = json.loads((Path(ws) / MARKS_FILE).read_text())
        return got if isinstance(got, dict) and got.get("marks") else None
    except (OSError, ValueError):
        return None


def asked_count(change: Mapping | None) -> int:
    """VER-shmark4: the things asked - one per mark, one per note of the change with no mark."""
    if not change:
        return 0
    return len(change.get("marks") or []) + int(change.get("other_notes") or 0)


def _kinds(m: Mapping) -> list[str]:
    from meshpipeline.application.mark_asks import asks_of
    return [str(a.get("kind") or "") for a in asks_of(m.get("ask") or {})]


def not_there(change: Mapping, *, parent: bool = True) -> str:
    """"" when every ask of the change is one a finished sheet takes at a place, else the plain reason."""
    if not parent:
        return "the finished mesh could not be read"
    for m in change.get("marks") or []:
        k = _kinds(m)
        if len(k) != 1:
            return "one place asks two things at once"
        if k[0] not in LOCAL_KINDS:
            return "a finished sheet takes a size or better shapes at a place"
    return ""


# #
# the finished run's own files
# #

def parent_dir(ws, job: str) -> Path | None:
    from meshpipeline.engines.mark_measure import PREV_DIR
    if not job:
        return None
    d = Path(ws) / PREV_DIR / str(job)[:64]
    return d if (d / "shell.bdf").is_file() else None


def parent_record(pdir: Path | None) -> dict:
    try:
        got = json.loads((Path(pdir) / "shell_run.json").read_text()) if pdir else {}
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def keep(folder, mesh) -> None:
    """The sheet as made kept in its work folder (KEPT_FILE)."""
    more = {k: np.asarray(v) for k in ("node_wall", "varies", "zoffs") if (v := getattr(mesh, k)) is not None}
    np.savez_compressed(Path(folder) / KEPT_FILE, xyz=mesh.xyz, quads=mesh.quads, trias=mesh.trias, wall=mesh.wall,
                        mid=np.asarray(list(mesh.mid), dtype=str), part=np.asarray(list(mesh.part), dtype=str),
                        said=json.dumps({"groups": {k: np.asarray(v).tolist() for k, v in mesh.groups.items()},
                                         "notes": list(mesh.notes), "part_names": dict(mesh.part_names)}), **more)


def kept(folder):
    """The sheet kept in a work folder, or None (made before it was kept)."""
    from meshpipeline.engines.shell_mesh import ShellMesh
    path = Path(folder) / KEPT_FILE
    if not path.is_file():
        return None
    with np.load(path, allow_pickle=False) as z:
        said = json.loads(str(z["said"]))
        return ShellMesh(xyz=z["xyz"], quads=z["quads"].reshape(-1, 4), trias=z["trias"].reshape(-1, 3), wall=z["wall"],
                         mid=z["mid"].tolist(), part=z["part"].tolist(),
                         groups={k: np.asarray(v, dtype=np.int64) for k, v in said["groups"].items()}, notes=said["notes"],
                         part_names=said["part_names"], **{k: z[k] for k in ("node_wall", "varies", "zoffs") if k in z.files})


def parent_mesh(pdir: Path | None):
    """The finished run's shell mesh (millimetres): as it was kept, else from its shell.bdf; None when there is neither."""
    if pdir is None:
        return None
    try:
        from meshpipeline.engines.shell_run import FOLDER
        if (mesh := kept(Path(pdir) / FOLDER)) is not None:
            return mesh
        from meshpipeline.engines.gmsh import shell_region_tools as RT
        mesh, _cad = RT.load_run(pdir)
        return mesh if mesh.n_elements else None
    except Exception:  # noqa: BLE001 - not read: the rebuild, said
        logger.warning("shell mark: the finished mesh was not read", exc_info=True)
        return None


# #
# measuring a mesh (millimetres)
# #

def _conn(mesh) -> list[list[int]]:
    return [list(map(int, q)) for q in mesh.quads] + [list(map(int, t)) for t in mesh.trias]


def centres(mesh) -> np.ndarray:
    return np.asarray([mesh.xyz[c].mean(axis=0) for c in _conn(mesh)]).reshape(-1, 3)


def _edge_mean(X: np.ndarray, conn, ids) -> float | None:
    L = [float(np.linalg.norm(X[c[i]] - X[c[i - 1]])) for e in ids for c in [conn[e]] for i in range(len(c))]
    return float(np.mean(L)) if L else None


def size_at(mesh, centre_mm, radius_mm: float, C: np.ndarray | None = None) -> float | None:
    """The mean element edge (mm) of the elements whose middles lie within `radius_mm` of the point; the three nearest
    when fewer lie there."""
    if mesh is None or not mesh.n_elements:
        return None
    C = centres(mesh) if C is None else C
    ids = _ball(mesh, C, centre_mm, float(radius_mm))
    if len(ids) < 3:
        d = np.linalg.norm(C - np.asarray(centre_mm, dtype=float), axis=1)
        ids = np.argsort(d)[:3].tolist()
    return _edge_mean(mesh.xyz, _conn(mesh), ids)


def free_loops(mesh) -> list[list[int]]:
    """The mesh's free-edge loops (outer edges and holes' rims), node lists in order."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    conn = _conn(mesh)
    return RT._loops(conn, frozenset(range(len(conn))))


def holes(mesh) -> list[dict]:
    """The holes' rims: {nodes, centre, spacing_mm, across_mm} for each free-edge loop small beside the part."""
    X = mesh.xyz
    diag = float(np.linalg.norm(X.max(axis=0) - X.min(axis=0))) if len(X) else 0.0
    out = []
    for lp in free_loops(mesh):
        P = X[lp]
        across = float(np.max(np.linalg.norm(P - P.mean(axis=0), axis=1))) * 2.0
        if across > HOLE_SHARE * diag:
            continue
        seg = np.linalg.norm(np.roll(P, -1, axis=0) - P, axis=1)
        out.append({"nodes": lp, "centre": P.mean(axis=0), "spacing_mm": float(seg.mean()), "across_mm": across,
                    "count": len(lp)})
    return out


def hole_at(mesh, centre_mm, radius_mm: float) -> dict | None:
    """The hole whose rim comes within the mark's radius of its centre (the nearest), on the sheet the mark is on; or None."""
    c = np.asarray(centre_mm, dtype=float)
    best = None
    own: set[int] | None = None
    for h in holes(mesh):
        if own is None:
            conn = _conn(mesh)
            C = centres(mesh)
            own = {v for e in SPLIT.linked(conn, range(len(conn)), int(np.argmin(np.linalg.norm(C - c, axis=1)))) for v in conn[e]}
        if h["nodes"][0] not in own:
            continue
        d = float(np.min(np.linalg.norm(mesh.xyz[h["nodes"]] - c, axis=1)))
        if d <= float(radius_mm) and (best is None or d < best[0]):
            best = (d, h)
    return best[1] if best else None


def step_of(ask: Mapping) -> float | None:
    """VER-shmark1: the share of the size there a relative ask asks (None for a size, shapes or a look)."""
    from meshpipeline.application import mark_asks as MA
    k = str(ask.get("kind") or "")
    f = ask.get("factor")
    if k == "finer":
        f = float(f) if f else MA.STEP
        if abs(f - MA.STEP_BIT) < 1e-6:
            return BIT_FINER
        if abs(f - MA.STEP_MUCH) < 1e-6:
            return MUCH_FINER
        return FINER if abs(f - MA.STEP) < 1e-6 else f
    if k == "coarser":
        f = float(f) if f else 1.0 / MA.STEP
        return COARSER if abs(f - 1.0 / MA.STEP) < 1e-6 else f
    return None


def resolve(ask: Mapping, measured_mm: float | None, standing_mm: float | None = None) -> tuple[float | None, str]:
    """VER-shmark1: the size a mark's ask asks there - a typed size as typed; "finer" / "coarser" a share of the size
    MEASURED there on the finished mesh (else the size the plan stands at there), "finer" never at or over it. (size,
    what it was read from: "typed" | "measured" | "planned" | "" when there is nothing to read it from)."""
    k = str(ask.get("kind") or "")
    if k == "size":
        v = ask.get("size_mm")
        return (float(v), "typed") if v and float(v) > 0 else (None, "")
    f = step_of(ask)
    if f is None:
        return None, ""
    base, src = (measured_mm, "measured") if measured_mm else (standing_mm, "planned")
    if not base or not base > 0:
        return None, ""
    h = float(base) * f
    if k == "finer":
        h = min(h, 0.95 * float(base))
    elif k == "coarser":
        h = max(h, 1.05 * float(base))
    return h, src


# #
# VER-shmark3: the change made on the finished mesh
# #

def _grading(mesh, ids: Iterable[int]) -> float:
    """The largest size step between neighbouring elements among `ids` and the elements beside them."""
    conn = _conn(mesh)
    X = mesh.xyz
    ids = {int(e) for e in ids}
    if not ids:
        return 1.0
    size = {}

    def sz(e):
        if e not in size:
            c = conn[e]
            size[e] = float(np.mean([np.linalg.norm(X[c[i]] - X[c[i - 1]]) for i in range(len(c))]))
        return size[e]

    edge_users: dict[tuple[int, int], list[int]] = {}
    for e, c in enumerate(conn):
        for i in range(len(c)):
            a, b = c[i - 1], c[i]
            edge_users.setdefault((min(a, b), max(a, b)), []).append(e)
    worst = 1.0
    for es in edge_users.values():
        if len(es) == 2 and (es[0] in ids or es[1] in ids):
            a, b = sz(es[0]), sz(es[1])
            worst = max(worst, max(a, b) / max(min(a, b), 1e-12))
    return worst


def _ball(mesh, C: np.ndarray, centre, r: float) -> list[int]:
    """The elements within `r` of a place that hang together with the one nearest it: a wall that stands close to the one marked,
    and another part beside it, are no part of the place."""
    d = np.linalg.norm(C - np.asarray(centre, dtype=float), axis=1)
    near = np.nonzero(d <= r)[0]
    return SPLIT.linked(_conn(mesh), near.tolist(), int(np.argmin(d))) if len(near) else []


def _under(mesh, C: np.ndarray, m: Mapping) -> tuple[set[str], dict | None, list[int]]:
    """What picked faces are on a sheet that knows them by no name, from the triangles of their surface (`on_tris`, mm): (the
    sheet's own faces that lie under them, None, []); else they are walls that stand on its lines, the rim or a joint of two
    faces: (nothing, the hole they are the wall of, the elements along them)."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines.shell_mesh import _normal
    from meshpipeline.engines.shell_places import tri_dist
    tris = np.asarray(m["on_tris"], dtype=float).reshape(-1, 3, 3)
    _d, at = cKDTree(C).query(tris.mean(axis=1))
    conn = _conn(mesh)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    big = np.linalg.norm(n, axis=1)
    N = np.asarray([_normal(mesh.xyz, np.asarray(conn[int(e)])) for e in at])
    flat = np.abs(np.einsum("ij,ij->i", N, n)) > 0.5 * big
    if 2.0 * float(big[flat].sum()) >= float(big.sum()):
        hit, times = np.unique([mesh.mid[int(e)] for e in at[flat]], return_counts=True)
        return set(hit[times >= FACE_SHARE * times.max()].tolist()), None, []
    faces: dict[tuple[int, int], list[str]] = {}
    for e, c in enumerate(conn):
        for a, b in zip(c, [*c[1:], c[0]], strict=True):
            faces.setdefault((a, b) if a < b else (b, a), []).append(mesh.mid[e])
    lines = [k for k, fs in faces.items() if len(fs) == 1 or len(set(fs)) > 1]
    nodes = np.unique(np.asarray(lines, np.int64).reshape(-1, 2))
    if not len(nodes):
        return set(), None, []
    long = float(np.median([np.linalg.norm(mesh.xyz[a] - mesh.xyz[b]) for a, b in lines]))
    on = set(nodes[tri_dist(mesh.xyz[nodes], tris) <= ON_WALL * long].tolist())
    hole = next((h for h in holes(mesh) if on >= set(h["nodes"])), None)
    along = {k for k in lines if k[0] in on and k[1] in on}
    return set(), hole, [] if hole is not None else [e for e, c in enumerate(conn) if any(
        ((a, b) if a < b else (b, a)) in along for a, b in zip(c, [*c[1:], c[0]], strict=True))]


def _off_ideal(mesh, ids) -> list[float]:
    """Each element's worst corner angle off its ideal (90 in a quad, 60 in a triangle), in degrees."""
    conn = _conn(mesh)
    X = mesh.xyz
    out = []
    for e in ids:
        c = conn[e]
        ideal = 90.0 if len(c) == 4 else 60.0
        worst = 0.0
        for i in range(len(c)):
            a, b, d = X[c[i - 1]], X[c[i]], X[c[(i + 1) % len(c)]]
            u, v = a - b, d - b
            cosv = float(u @ v / max(np.linalg.norm(u) * np.linalg.norm(v), 1e-300))
            worst = max(worst, abs(math.degrees(math.acos(max(-1.0, min(1.0, cosv)))) - ideal))
        out.append(worst)
    return out


def shape_there(before, after, place: Iterable[int]) -> dict[str, list]:
    """What a change made of the shapes at a place (`place`: its elements in the mesh before), [before, after], read on the two
    meshes: the worst corner angle off its ideal and the mean of the elements' worst (degrees, to the digit they are told
    with; an element that stayed counts on both sides), the triangles and irregular points, and the elements past the
    solver's limits."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    new, gone = RT.changed_elements(before, after)
    stayed = _off_ideal(before, sorted({int(e) for e in place} - set(gone)))
    sides = [[*stayed, *_off_ideal(before, gone)], [*stayed, *_off_ideal(after, new)]]
    return {"worst_deg": [round(max(v, default=0.0), 1) for v in sides], "mean_deg": [round(float(np.mean(v or [0.0])), 1) for v in sides],
            "flaws": [RT._flaws_of(before, gone), RT._flaws_of(after, new)],
            "past": [RT._limits(before)["past"], RT._limits(after)["past"]]}


def shape_better(s: Mapping[str, list]) -> bool:
    """Whether the shapes at a place are better by what is told of them (shape_there): fewer triangles and irregular points,
    or, with as many, fewer elements past the limits, then a smaller worst angle, then a smaller mean."""
    was, now = ([s[k][n] for k in ("flaws", "past", "worst_deg", "mean_deg")] for n in (0, 1))
    return now < was


#: what a corner angle is told against
IDEAL = "degrees off the ideal (90 in a quad, 60 in a triangle)"


def shape_words(s: Mapping[str, list]) -> str:
    """The shapes at a changed place in words, every figure before and after."""
    (w0, w1), (m0, m1), (f0, f1), (p0, p1) = s["worst_deg"], s["mean_deg"], s["flaws"], s["past"]
    said = f"worst corner angle there {w0:.1f} -> {w1:.1f} {IDEAL}, {m0:.1f} -> {m1:.1f} on average"
    if f0 != f1:
        said = f"triangles and points without four elements round them there {f0} -> {f1}; {said}"
    return said + (f"; elements past the solver's limits {p0} -> {p1}" if p0 != p1 else "")


def _ways(mesh, ids: Iterable[int]) -> dict | None:
    """The two sizes of these elements where one number is not true of them (engines/cell_ways.of); else None."""
    from meshpipeline.engines import cell_ways as CW
    ids = np.asarray(sorted({int(e) for e in ids}), np.int64)
    n = len(mesh.quads)
    quads, trias = np.asarray(mesh.quads, np.int64).reshape(-1, 4), np.asarray(mesh.trias, np.int64).reshape(-1, 3)
    return CW.of(np.asarray(mesh.xyz, float), quads[ids[ids < n]], trias[ids[ids >= n] - n]) if len(ids) else None


def _two_there(mesh, ids: Iterable[int]) -> str:
    """These two sizes in words, with the rows counted; "" where one number says it."""
    from meshpipeline.engines import cell_ways as CW
    got = _ways(mesh, ids)
    return "; ".join(w for w in (CW.words(got), CW.rows_said(got)) if w) if got else ""


def _made(before, after, place: Iterable[int], new_ids: Sequence[int]) -> list[int]:
    """The new elements that stand where `place` stood: those nearest one of its own, not the rows round them that lead to the kept
    mesh's size."""
    from scipy.spatial import cKDTree
    place, new = {int(e) for e in place}, list(new_ids)
    was = cKDTree(centres(before)).query(centres(after)[new])[1].tolist() if new else []
    return [e for e, old in zip(new, was, strict=True) if old in place] or new


def _apply(mesh, cad, name: str, args: dict):
    """One mark tool in a process of its own: its ToolResult. One that crashes or stands still raises (RT.ToolStopped), which
    ends its place in `local`: the row says how it ended, and nothing else is tried there in its stead."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    return RT.apply_apart(mesh, cad, name, args)


def _held(C: np.ndarray, box: Sequence[float]) -> np.ndarray:
    """Which of these points lie in a box (its two corners, mm)."""
    return ((C >= np.asarray(box[:3], float)) & (C <= np.asarray(box[3:], float))).all(axis=1)


def _in_box(mesh, C: np.ndarray, box: Sequence[float], centre, r_mark: float) -> list[int]:
    """The elements that stand in a box, where the box is not about one hole whose rim is all in it (its rings are laid anew then); []
    where none does. The ball round a box over a long bend holds the holes beside it: 1.5 mm asked for the bend was given to a
    hole's 1 mm ring 20 mm away, and the bend stood as it was (22 Dec)."""
    hole = hole_at(mesh, centre, r_mark)
    if hole is not None and _held(np.asarray(mesh.xyz, float)[list(hole["nodes"])], box).all():
        return []
    return np.flatnonzero(_held(C, box)).tolist()


def _there(before, after, place: Iterable[int], new_ids: Sequence[int], measured: float | None, box: Sequence[float] | None,
           asked: float | None = None) -> dict:
    """The size a place had and has now, as it is told: a box's from every element that stands in it. With a size `asked`: whether that
    stands there now (`as_asked`, SIZE_BAND) and how far off it is (`off`, 0 at it), both sizes where the elements have two."""
    from meshpipeline.engines import cell_ways as CW
    place = [int(e) for e in place]
    now = np.flatnonzero(_held(centres(after), box)).tolist() if box else []
    now = now or _made(before, after, place, new_ids)
    mean = _edge_mean(after.xyz, _conn(after), now)
    out = {"there_mm": [measured, mean], "there_two": [_two_there(before, place), _two_there(after, now)]}
    if not asked or not mean:
        return out
    two = _ways(after, now)

    def is_met(v: float) -> bool:
        return SIZE_BAND[0] * asked <= v <= SIZE_BAND[1] * asked
    return {**out, "as_asked": CW.met(two, asked, is_met) if two else is_met(mean),
            "off": max(abs(math.log(v / asked)) for v in (CW.held(two) if two else [mean]))}


def _rim_there(mesh, hole: Mapping, base: float, asked: float | None) -> dict:
    """The same of a hole's edge: the size along it."""
    now = _rim_mm(mesh, hole)
    return {"there_mm": [base, now], **({"as_asked": SIZE_BAND[0] * asked <= now <= SIZE_BAND[1] * asked, "off": abs(math.log(now / asked))}
                                        if asked and now else {})}


def _nearer(mesh, cad, got: tuple[Any, dict], h: float, src: str, measured: float | None, **at) -> tuple[Any, dict]:
    """The way that made the size asked at a place, by what each measures there: the elements laid anew (`got`), or, where that size does
    not stand there, the old ones cut where they stand; the nearer of the two where neither has it. With fixed neighbours Gmsh laid
    5.09 mm for 2.5 mm asked on one processor and nothing usable on another, and the first was told as done (22 Dec)."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    if got[1].get("as_asked") is not False or not measured or h >= float(measured):
        return got
    try:
        cut = _cut_there(mesh, cad, {k: v for k, v in got[1].items() if k in ("kind", "ordinal", "where", "measured_mm", "size_mm", "asked_mm", "source")}
                         | {"ok": False}, h, src, measured, "the elements laid anew there did not have the size asked", **at)
    except RT.ToolStopped as exc:                       # (what was laid stands, told as not as asked)
        got[1]["note"] = f"{got[1].get('note') or ''}; cutting the old elements instead: {exc}"
        return got
    return cut if cut[1].get("ok") and cut[1].get("off", math.inf) < got[1]["off"] else got


def _one_mark(mesh, cad, m: Mapping, mids: Mapping[str, list[str]] | None) -> tuple[Any, dict]:
    """One mark's change on `mesh` (mm): (the new mesh, what was done {ok, kind, where, size_mm, from, region (the
    finished mesh's element ids redone), note}); the mesh as it was when nothing could be done."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    ask = (m.get("ask") or {})
    kind = str(ask.get("kind") or "")
    C = centres(mesh)
    centre = np.asarray(m["center_m"], dtype=float) * 1000.0 if m.get("center_m") else None
    r_mark = float(m.get("radius_m") or 0.0) * 1000.0
    info: dict = {"ok": False, "kind": kind, "ordinal": m.get("ordinal")}
    region: list[int] = []
    along: list[int] = []
    wall_of = None
    triangles = not len(mesh.quads)                     # (a sheet of triangles)
    if m.get("picked") and mids:
        # a face part: the elements of the mid-faces the picked CAD faces lie on
        want = {str(f) for f in m.get("faces") or ()}
        on = {mid for mid, fs in mids.items() if want & set(fs)}
        if not on and m.get("on_tris"):
            # (faces the sheet knows by no name, a surface file's or a mix's: what of the sheet lies under them)
            on, wall_of, along = _under(mesh, C, m)
        region = along or [e for e, mid in enumerate(mesh.mid) if mid in on]
        info["where"] = "edge" if along else "face"
        if wall_of is not None:
            centre = np.asarray(wall_of["centre"], dtype=float)
        if region and centre is None:
            centre = C[region].mean(axis=0)
    if centre is None:
        info["note"] = "the mark has no place on the mesh"
        return mesh, info
    box = m.get("box_mm") if not region and kind != "quality" and not m.get("places") else None
    if box:
        region = _in_box(mesh, C, box, centre, r_mark)
        box = box if region else None
        if box:
            info["where"] = "box"
    at_hole = float(wall_of["across_mm"]) / 2.0 if wall_of is not None else 0.0
    here = _edge_mean(mesh.xyz, _conn(mesh), region) if region else size_at(mesh, centre, max(r_mark, at_hole, 1e-6), C)
    if not region:
        r_spot = max(r_mark, SPOT_ELEMENTS * (here or 0.0) / 2.0)
        info["where"] = "spot"
    else:
        r_spot = 0.0
    # VER-shmark7: a spot that lists a face the mid-surface has no face for (a hole's wall, collapsed to its rim) is
    # about that hole - snapped to it from further out
    wall = bool(mids) and any(str(f) not in {x for fs in (mids or {}).values() for x in fs} for f in m.get("faces") or ())
    snap = max(r_mark, 0.5 * (here or 0.0)) * (3.0 if wall else 1.0)
    hole = wall_of or (hole_at(mesh, centre, snap) if not region else None)
    measured = here
    if kind == "script":
        around = [(np.asarray(p["center_m"], dtype=float) * 1000.0, float(p.get("radius_m") or 0.0) * 1000.0, p.get("box_mm"))
                  for p in m.get("places") or [m] if p.get("center_m")]
        area = region or sorted({e for at, r, box in around for e in (box and _in_box(mesh, C, box, at, r))
                                 or _ball(mesh, C, at, max(r, 0.5 * float(size_at(mesh, at, 1e-6, C) or 0.0)))})
        if not area:
            info["note"] = "no element of the sheet lies at that place"
            return mesh, info
        got = RT.apply_tool(mesh, cad, "script", {"area": area, "code": ask.get("code"), "cores": int(m.get("cores") or 1)})
        if not got.ok:
            info["note"] = got.note
            return mesh, info
        new_ids, gone = RT.changed_elements(mesh, got.mesh)
        info.update(ok=True, region=gone, note=got.note, laid=got.facts["laid"], made=[len(gone), len(new_ids)],
                    there_mm=[_edge_mean(mesh.xyz, _conn(mesh), gone) if gone else None,
                              _edge_mean(got.mesh.xyz, _conn(got.mesh), new_ids) if new_ids else None],
                    there_two=[_two_there(mesh, gone), _two_there(got.mesh, new_ids)])
        return got.mesh, info
    if kind == "quality":
        reg = region or _ball(mesh, C, centre, max(r_spot, at_hole) + 1.5 * (here or 0.0))
        reg_r = RT.grow(mesh, RT.region_from_elements(reg), 1).elements
        got, how = _quality_steps(mesh, cad, reg_r, centre, hole)
        if got is None:
            # (nothing laid there had fewer triangles and knots: the mesh kept as it was there and said - meshing the
            # whole part again would change everything else and could not promise better shapes at the mark)
            ids = sorted(reg_r)
            n_tri = sum(1 for e in ids if e >= len(mesh.quads))
            n_knot = max(0, RT._flaws_of(mesh, ids) - n_tri)
            worst = max(_off_ideal(mesh, ids), default=0.0)
            info.update(ok=True, how="kept", unchanged=True, region=[],
                        note=triangles_kept_words(worst) if triangles else quality_kept_words(n_tri, n_knot, hole is not None, worst))
            return mesh, info
        _new, gone = RT.changed_elements(mesh, got.mesh)
        info.update(ok=True, how=how, region=gone, shape=shape_there(mesh, got.mesh, reg_r), size_mm=measured, measured_mm=measured, note=got.note,
                    laid=got.facts.get("laid") or ("rows" if how in QUALITY_ROWS else "free"))
        return got.mesh, info
    if hole is not None:
        base = float(hole["spacing_mm"])
        h, src = resolve(ask, base)
        info.update(where="hole", measured_mm=round(base, 4))
        if h is None:
            info["note"] = "no size could be read for the mark"
            return mesh, info
        # (the washer laid again at the size asked: one concentric ring by default, then graded into the panel)
        rings = int(ask.get("rings") or WASHER_RINGS)
        rim = set(hole["nodes"])
        round_it = [e for e, c in enumerate(_conn(mesh)) if rim & set(c)]
        if triangles and h < base:
            return _cut_there(mesh, cad, info, h, src, base, "", area=round_it, hole=hole)
        got = _apply(mesh, cad, "hole_size", {"hole": [int(hole["nodes"][0])], "size_mm": h, "rings": rings,
                                              "count_slack": 0.1 if src == "typed" else SHARE_SLACK})
        why = got.note
        if got.ok:
            new_ids, gone = RT.changed_elements(mesh, got.mesh)
            why = worse_why(mesh, gone, got.mesh, new_ids, got.facts.get("laid", "free"))
        if got.ok and not why:
            info.update(ok=True, size_mm=round(h, 4), source=src, region=gone, note=got.note, rings=rings,
                        **_rim_there(got.mesh, hole, base, h if src == "typed" else None), laid=got.facts.get("laid", "free"), rim=[int(hole["count"]), None],
                        grading=round(_grading(got.mesh, new_ids), 3))
            return got.mesh, info
        # (no rings fit there: the elements round the hole cut in place)
        return _cut_there(mesh, cad, info, h, src, base, why, area=round_it, hole=hole)
    h, src = resolve(ask, measured)
    if h is None:
        info["note"] = "no size could be read for the mark"
        return mesh, info
    info.update(measured_mm=round(float(measured or 0.0), 4), size_mm=round(h, 4), asked_mm=round(h, 4), source=src)
    asked = h if src == "typed" else None
    if along or (triangles and measured and h < float(measured)):
        # (along the sheet's own edge the edge is what is asked about, and a refill keeps it; triangles cut in four stay
        #  as good as they were)
        return _cut_there(mesh, cad, info, h, src, measured, "the edge itself cannot be laid coarser in place"
                          if along and measured and h >= float(measured) else "",
                          centre=None if region else centre, reach=r_mark, area=region)
    last = ""
    best, tried = None, list[int]()
    core = region or _ball(mesh, C, centre, r_spot)
    # (a place filled without rows never takes in most of the part, unless the place asked does: then no further than this)
    half = max(r_spot, float(np.sort(np.linalg.norm(C - centre, axis=1))[len(C) // 2]))
    most = math.inf
    widen = 1.0
    reach = r_spot + 2.0 * float(here or h)
    for _ in range(3):
        if region:
            reg = region
        else:
            # (the spot's ball, and room round it for the size to change at most GROWTH a row out to the kept mesh:
            # the room set from the kept mesh's own spacing where the area ends)
            for _k in range(5):
                reach = min(reach, most)
                reg = _ball(mesh, C, centre, reach)
                loops = RT._region_boundary(mesh, reg) if reg else []
                outer = next((lp for lp in loops if lp.outer), None)
                edge = RT._loop_spacing(mesh.xyz, list(outer.nodes)) if outer is not None else float(here or h)
                # (VER-shmark5: room for a band of rows growing at most GROWTH a row, the spot laid as a grid)
                need = widen * (max(r_spot, RT.grid_core(h, measured) * h) + sum(RT._band_widths(h, edge, GROWTH))
                                + edge)
                if reach >= min(need, most):
                    break
                reach = need
        if not reg or (last and reg == tried):
            break
        tried = reg
        got = _apply(mesh, cad, "remesh_sized", {"region": reg, "size_mm": h, "growth": GROWTH,
                                                 "centre_mm": [float(x) for x in centre], "core_mm": r_spot or None})
        if not got.ok:
            last = got.note
            if "off the mid-surface" in got.note and measured and h > 1.2 * float(measured):
                # (VER-shmark5: coarser cells on a curved surface stand off it: as coarse as the curve there allows -
                # the size taken halfway back (geometric) towards what stood, the same area tried again)
                h = math.sqrt(h * float(measured))
                info.update(size_mm=round(h, 4), curve_held=True)
                continue
            widen *= 1.4
            reach *= 1.4
            continue
        new_ids, gone = RT.changed_elements(mesh, got.mesh)
        g = _grading(got.mesh, new_ids)
        laid = got.facts.get("laid", "free")
        if laid == "free" and not region and 2 * len(gone) > mesh.n_elements and most > half:
            most, reach, last = half, half, "the change would take in most of the part"
            continue
        worse = worse_why(mesh, gone, got.mesh, new_ids, laid)
        if worse:
            # (more triangles or knots than stood there, or skewed rows: the area one row wider and tried again; the
            # reason no rows fitted said with it)
            gw = got.note.split("(no grid: ", 1)[1].rstrip(")") if "(no grid: " in got.note else ""
            last = worse + (f" (no clean rows fit there: {gw})" if gw else "")
            widen *= 1.4
            reach *= 1.4
            continue
        if best is None or g < best[0]:
            best = (g, got, gone)
        if g > STEP_MAX and not region and widen < 2.5 and laid not in LAID_IN_ROWS:
            # (a 2:1 row doubles its cells by itself: an area laid in rows is held to its rows' widths instead)
            last = f"the size changed by {g:.2f} a row at the edge"
            widen *= 1.4
            reach *= 1.4
            continue
        if info.get("curve_held"):
            got.note += "; the size kept as coarse as the curve there allows (coarser would stand off the surface)"
        info.update(ok=True, region=gone, note=got.note, grading=round(g, 3), core=len(core), laid=laid,
                    **_there(mesh, got.mesh, core, new_ids, measured, box, asked))
        return _nearer(mesh, cad, (got.mesh, info), h, src, measured, centre=centre, reach=r_mark, area=region, box=box)
    if best is not None and best[0] <= STEP_SOFT:
        # (no room to grade it gentler: the gentlest kept, its step at the edge said)
        g, got, gone = best
        info.update(ok=True, region=gone, grading=round(g, 3), core=len(core), laid=got.facts.get("laid", "free"),
                    note=got.note + f"; the size changes by up to {g:.2f} a row where it meets the kept mesh",
                    **_there(mesh, got.mesh, core, RT.changed_elements(mesh, got.mesh)[0], measured, box, asked))
        return _nearer(mesh, cad, (got.mesh, info), h, src, measured, centre=centre, reach=r_mark, area=region, box=box)
    return _cut_there(mesh, cad, info, h, src, measured, last or "the area round the mark could not be redone", centre=centre,
                      reach=r_mark, area=region, box=box)


def _rim_mm(mesh, hole: Mapping) -> float | None:
    """The spacing along a hole's edge on the mesh as it is now."""
    now = min(holes(mesh), key=lambda h: float(np.linalg.norm(h["centre"] - hole["centre"])), default=None)
    return float(now["spacing_mm"]) if now is not None and float(np.linalg.norm(now["centre"] - hole["centre"])) \
        < 0.5 * float(hole["across_mm"]) else None


def _cut_there(mesh, cad, info: dict, h: float, src: str, measured: float | None, why: str, *, centre=None, reach: float = 0.0,
               area: Iterable[int] = (), hole: Mapping | None = None, box: Sequence[float] | None = None) -> tuple[Any, dict]:
    """A finer size where no clean rows can be laid: the elements that stand there cut in place, one row round them fitted in
    quads (gmsh/shell_split) - or the mesh as it was, with both reasons."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    info["note"] = why
    if not measured or h >= float(measured):
        return mesh, info
    area = sorted(int(e) for e in area)
    got = _apply(mesh, cad, "split_in_place", {"centre_mm": None if area or centre is None else [float(x) for x in centre],
                                               "core_mm": float(reach), "area": area, "ratio": float(measured) / h})
    if not got.ok:
        info["note"] = f"{why}{'; and ' if why else ''}cut where they stand, {got.note}"
        return mesh, info
    new_ids, gone = RT.changed_elements(mesh, got.mesh)
    C = centres(mesh)
    if worse := worse_why(mesh, gone, got.mesh, new_ids, got.facts["laid"]):
        info["note"] = f"{why}{'; and ' if why else ''}cut where they stand, {worse}"
        return mesh, info
    info.update(ok=True, size_mm=round(h, 4), source=src, region=gone, note=got.note, laid=got.facts["laid"],
                **(_rim_there(got.mesh, hole, float(measured), h if src == "typed" else None) if hole is not None else
                   _there(mesh, got.mesh, area or _ball(mesh, C, centre, max(reach, float(measured) / 2.0)), new_ids, measured, box,
                          float(info.get("asked_mm") or h) if src == "typed" else None)),
                cut_by=got.facts["by"], instead_of=why, grading=round(_grading(got.mesh, new_ids), 3))
    return got.mesh, info


#: "better quality here" on a sheet of triangles that changed nothing
def triangles_kept_words(worst: float) -> str:
    """The same of a sheet of triangles, whose shapes evening out made no better (`worst`: the worst corner angle there)."""
    return (f"Nothing was changed at the mark: the shapes there were as good already, evening out the triangles made them no better "
            f"(worst corner angle {worst:.1f} {IDEAL}). A finer size there or a wider marked area is what could change it")


def quality_kept_words(n_tri: int, n_knot: int, at_hole: bool, worst: float) -> str:
    """VER-shmark6: what is said when "better quality here" changed nothing - that nothing changed, why, and what the
    user can try. `worst`: the worst corner angle there, off its ideal."""
    had = []
    if n_tri:
        had.append(f"{n_tri} triangle{'s' if n_tri != 1 else ''}")
    if n_knot:
        had.append(f"{n_knot} point{'s' if n_knot != 1 else ''} where more or fewer than four elements meet")
    tried = "rows, " + ("rings round the hole, " if at_hole else "") + "and smoothing"
    why = (f"none of the ways tried ({tried}) gave fewer than the {' and '.join(had)} there, or better angles than they have" if had else
           "the shapes there were as good already, all four-sided and regular")
    why += f" (worst corner angle {worst:.1f} {IDEAL})"
    # (a plain fact on the kept route: no ask to type - re-audit 8 fea D16)
    return (f"Nothing was changed at the mark: {why}. A finer size there or a wider marked area is what could change "
            "it")


#: VER-shmark5: "better quality here" - the steps tried in turn (rows first, a hole's zone, smoothing last); the first
#: that leaves fewer triangles + knots in the area it changed is kept
QUALITY_ROWS = ("rows", "strip rows", "junction rows", "hole zone")


def _quality_steps(mesh, cad, reg, centre, hole) -> tuple[Any, str]:
    """VER-shmark5: the first step that lowers triangles + knots where it changed the mesh: (its ToolResult, how it was
    laid), or (None, "") when none does."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    steps: list[tuple[str, str, dict]] = []
    ids = sorted(int(e) for e in reg)
    C = centres(mesh)
    seed = ids[int(np.argmin(np.linalg.norm(C[ids] - np.asarray(centre, dtype=float), axis=1)))]
    fs = RT.four_sided_area(mesh, cad, pick=RT.region_from_elements(ids), seed_element=seed) if len(mesh.quads) else ""
    if not isinstance(fs, str):
        steps.append(("rows", "remesh_rows", {"region": fs.region, "corners": list(fs.corners)}))
    if len(mesh.quads):                                 # (rows are quads: a sheet of triangles is evened out)
        steps.append(("strip rows", "strip_rows", {"point_xyz": [float(x) for x in centre]}))
        steps.append(("junction rows", "junction_rows", {"region": ids}))
    if hole is not None and len(mesh.quads):
        steps.append(("hole zone", "set_hole_rings", {"hole": [int(hole["nodes"][0])], "rings": 2}))
    steps.append(("evened out", "smooth", {"region": ids, "iterations": 10}))
    for how, name, args in steps:
        got = _apply(mesh, cad, name, args)
        if not got.ok or got.mesh is mesh:
            continue
        new_ids, gone = RT.changed_elements(mesh, got.mesh)
        if not new_ids:
            continue
        was, now = (_edge_mean(q.xyz, _conn(q), i) or 0.0 for q, i in ((mesh, gone), (got.mesh, new_ids)))
        if not was / STEP_MAX <= now <= was * STEP_MAX:
            continue                                    # (better shapes are asked, not another size)
        if how == "evened out":
            # (smoothing moves nodes only: kept when the shapes there are better by what is told of them, no more past the limits)
            if shape_better(shape_there(mesh, got.mesh, reg)):
                return got, how
            continue
        if RT._flaws_of(got.mesh, new_ids) < RT._flaws_of(mesh, gone):
            return got, how
    return None, ""


#: VER-shmark5: how a mark tool may have laid its area in rows (a hole zone, a grid with 2:1 rows, rows): its knots are
#: the layout's own (corners, 2:1 cells), so only its triangles are held to what stood there
LAID_IN_ROWS = ("zone", "rings", "grid", "rows", "split")


def flaws_rise(before, gone, after, new_ids, laid: str = "free") -> bool:
    """VER-shmark3: whether a change leaves more triangles, or more knots (inside nodes without four elements round
    them), in the area it changed than that area had. VER-shmark5: an area laid in rows (LAID_IN_ROWS) only may not
    leave more triangles."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    if not len(before.quads):
        return False                                    # (a sheet of triangles: its shapes are what counts, held by the limits)
    if laid in LAID_IN_ROWS:
        q_a, q_b = len(after.quads), len(before.quads)
        return sum(1 for e in new_ids if e >= q_a) > sum(1 for e in gone if e >= q_b)
    return RT._flaws_of(after, new_ids) > RT._flaws_of(before, gone)


def worse_why(before, gone, after, new_ids, laid: str = "free") -> str:
    """VER-shmark3/6: why a change is not kept - more triangles or knots than the area had (flaws_rise), or, laid in
    rows, cells more skewed than the mesh allows (skew_rise); "" when it may be kept."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    if flaws_rise(before, gone, after, new_ids, laid):
        return "the change there would leave more triangles or knots than it had"
    if laid in LAID_IN_ROWS:
        return RT.skew_rise(before, gone, after, new_ids)
    return ""


#: VER-shmark7: the rings of the washer a hole asked a new size is laid with, unless the user says (his picture: one)
WASHER_RINGS = 1
#: VER-shmark7: a mark the local change could not make without making the mesh worse there
KEPT_WORDS = "nothing was changed there: the mesh is as it was"


def local(mesh, cad, change: Mapping, record: Mapping | None = None) -> tuple[Any, dict]:
    """VER-shmark3: every mark of the change made on the finished mesh `mesh` (mm), its mid-surface `cad`: (the new mesh,
    {"marks": [...], "region": the finished mesh's element ids redone}). A mark that cannot be made there leaves the mesh
    as it was, with why."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    from meshpipeline.engines.gmsh import shell_split as SS

    mids = {str(m.get("id")): [str(f) for f in m.get("faces") or ()] for m in (record or {}).get("mids") or []}
    cur = mesh
    done = []
    region: set[int] = set()
    for m in change.get("marks") or []:
        try:
            new, info = _one_mark(cur, cad, m, mids)
            if info.get("ok") and new is not cur:
                if not len(cur.quads):
                    new = SS.in_triangles(new)          # (a sheet of triangles stays one)
                new_ids, gone = RT.changed_elements(cur, new)
                worse = "" if info.get("kind") == "script" and (new_ids or gone) else \
                    worse_why(cur, gone, new, new_ids, str(info.get("laid") or "free")) if new_ids else \
                    "no other elements came out there"
                if worse:
                    info = {**info, "ok": False, "note": worse}
        except Exception as exc:  # noqa: BLE001 - that place stays as it was, with the tool's own words; the other marks go on
            logger.warning("shell mark: mark %s was not made", m.get("ordinal"), exc_info=True)
            new, info = cur, {"ordinal": m.get("ordinal"), "ok": False,
                              "note": str(exc) if isinstance(exc, RT.ToolStopped) else f"{type(exc).__name__}: {str(exc)[:300]}"}
        if not info.get("ok"):
            # VER-shmark7: the finished mesh stays there as it was, said - never the whole part meshed again
            logger.info("shell mark: mark %s kept as it was (%s)", m.get("ordinal"), str(info.get("note"))[:300])
            done.append({**info, "ok": True, "kept": True, "unchanged": True, "region": [],
                         "note": KEPT_WORDS, "why": str(info.get("note") or "")})
            continue
        if cur is not mesh:
            # (ids of a later mark are on the mesh after the earlier ones: told as elements of the finished mesh)
            region |= set(_gone_in(mesh, cur, new)[1])
        else:
            region |= set(info.get("region") or [])
        done.append(info)
        cur = new
    return cur, {"marks": done, "region": sorted(region)}


def _gone_in(base, before, after) -> tuple[list[int], list[int]]:
    """Elements of `base` that a step from `before` to `after` replaced."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    _new, gone_b = RT.changed_elements(before, after)
    kb = RT._elem_keys(base)
    conn = _conn(before)
    keys = {tuple(sorted(tuple(np.round(before.xyz[v], 3)) for v in conn[e])) for e in gone_b}
    return [], sorted(e for k, e in kb.items() if k in keys)


# #
# VER-shmark4: the facts of a change, measured
# #

def facts(before, after, change: Mapping | None, *, region: Iterable[int] | None = None, cad=None) -> dict:
    """The measured facts of one change run: per mark the size there before -> after (and a hole's count round), the
    elements changed outside the marked areas, the element count before -> after, the size at three other features
    before -> after, the gap of the new elements to the mid-surface, the elements past Nastran's limits before -> after,
    whether "everything else stays as it was" holds, and the count of things asked."""
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    out: dict[str, Any] = {"rule": RULE_FACTS, "asked": asked_count(change),
                           "elements": [int(before.n_elements), int(after.n_elements)]}
    Cb, Ca = centres(before), centres(after)
    new, gone = RT.changed_elements(before, after)
    marked: set[int] = {int(e) for e in region or ()}
    rows = []
    for m in (change or {}).get("marks") or []:
        if not m.get("center_m"):
            rows.append({"ordinal": m.get("ordinal"), "kind": _kinds(m)[:1]})
            continue
        c = np.asarray(m["center_m"], dtype=float) * 1000.0
        r = max(float(m.get("radius_m") or 0.0) * 1000.0, 1e-6)
        row = {"ordinal": m.get("ordinal"), "kind": (_kinds(m) or [""])[0]}
        if m.get("box_mm") and (held := _in_box(before, Cb, m["box_mm"], c, r)):
            # (what stands in the box, as it was changed: the ball round it holds what lies beside it)
            now = np.flatnonzero(_held(Ca, m["box_mm"])).tolist()
            rows.append({**row, "size_mm": [_edge_mean(before.xyz, _conn(before), held), _edge_mean(after.xyz, _conn(after), now)]})
            continue
        row["size_mm"] = [size_at(before, c, r, Cb), size_at(after, c, r, Ca)]
        hb, ha = hole_at(before, c, r), hole_at(after, c, r)
        if hb is not None:
            row["hole_round"] = [int(hb["count"]), int(ha["count"]) if ha else None]
            # (VER-shmark8: the spacing along the hole's edge before -> after, told with the size asked)
            row["hole_mm"] = [round(float(hb["spacing_mm"]), 4), round(float(ha["spacing_mm"]), 4) if ha else None]
        rows.append(row)
    out["marks"] = rows
    outside = [e for e in gone if e not in marked]
    out["changed_outside"] = len(outside)
    out["changed"] = [len(gone), len(new)]
    out["rest_kept"] = not outside
    out["past"] = [RT._limits(before)["past"], RT._limits(after)["past"]]
    out["trias"] = [int(len(before.trias)), int(len(after.trias))]
    # three other features: the holes nearest the first mark that are not at a mark, their spacing before -> after
    feats = []
    first = next((np.asarray(m["center_m"], float) * 1000.0 for m in (change or {}).get("marks") or []
                  if m.get("center_m")), None)
    hs = holes(before)
    ha_all = holes(after)
    if first is not None:
        hs.sort(key=lambda h: float(np.linalg.norm(h["centre"] - first)))
    for h in hs:
        if any(m.get("center_m") and float(np.min(np.linalg.norm(
                before.xyz[h["nodes"]] - np.asarray(m["center_m"], float) * 1000.0, axis=1)))
                <= max(float(m.get("radius_m") or 0.0) * 1000.0, 1e-6) for m in (change or {}).get("marks") or []):
            continue
        twin = min(ha_all, key=lambda g: float(np.linalg.norm(g["centre"] - h["centre"])), default=None)
        if twin is not None and float(np.linalg.norm(twin["centre"] - h["centre"])) > 0.5 * h["across_mm"]:
            twin = None
        feats.append({"at_mm": [round(float(v), 1) for v in h["centre"]],
                      "spacing_mm": [round(h["spacing_mm"], 4), round(twin["spacing_mm"], 4) if twin else None],
                      "round": [h["count"], twin["count"] if twin else None]})
        if len(feats) == 3:
            break
    out["features"] = feats
    if cad is not None and new:
        conn = _conn(after)
        nodes = sorted({v for e in new for v in conn[e]})[:4000]
        P = after.xyz[nodes]
        try:
            out["gap_mm"] = round(float(np.max(np.linalg.norm(cad.project(P) - P, axis=1))), 4)
        except Exception:  # noqa: BLE001 - not measured, not said
            pass
    return out


# #
# the shell route's two calls (engines/shell_run)
# #

def prepare(ws, out, record: Mapping | None) -> dict | None:
    """VER-shmark3, before the shell is meshed: a change asked by marks on a finished shell, made on that mesh ({"mesh",
    "applied", "change", "parent", "local", "cad"}); None when the run is no such change. A change that cannot be made there
    ends with the reason (ValueError): the finished mesh stands and nothing else is meshed."""
    change = marks_in(ws)
    if not change:
        return None
    pdir = parent_dir(ws, str(change.get("job") or ""))
    pmesh = parent_mesh(pdir)
    if why := not_there(change, parent=pmesh is not None):
        raise ValueError(why)
    from meshpipeline.engines.gmsh import shell_region_tools as RT
    brep = Path(out) / "midsurface.brep"
    cad = RT.MidSurface(brep) if brep.exists() else None
    new, info = local(pmesh, cad, change, record)
    if all(d.get("kept") for d in info["marks"]):
        raise ValueError("; ".join(dict.fromkeys(str(d.get("why") or d.get("note")) for d in info["marks"])))
    return {"mesh": new, "applied": {"quality": {}, "mark_local": {k: v for k, v in info.items() if k != "region"}},
            "change": change, "parent": pmesh, "local": info, "cad": cad}


def finish(rec: dict, mark: Mapping, mesh, applied: Mapping | None) -> None:
    """VER-shmark4: the measured facts of a change made on the finished shell (rec["mark_change"]). Never raises."""
    try:
        rows = (mark.get("local") or {}).get("marks") or []
        rec["mark_change"] = facts(mark["parent"], mesh, mark["change"], region=mark["local"].get("region"), cad=mark.get("cad"))
        told = {r.get("ordinal"): r for r in rec["mark_change"].get("marks") or []}
        rec["mark_change"]["marks_done"] = [
            {**{k: v for k, v in m.items() if k != "region"},
             # (a size judged as asked or not is told by the numbers it was judged by)
             "there_mm": m["there_mm"] if "as_asked" in m else
             (told.get(m.get("ordinal")) or {}).get("hole_mm" if m.get("where") == "hole" else "size_mm") or m.get("there_mm")}
            for m in rows]
        # VER-shmark8: each mark's row of the asks says what was made there, measured
        local_rows(applied, rec["mark_change"])
    except Exception:  # noqa: BLE001 - the facts are lost, never the mesh
        logger.warning("shell mark: the change's facts were not measured", exc_info=True)


#: VER-shmark8: a typed size at a mark is told met when the size measured there is within this band of it
SIZE_BAND = (0.7, 1.4)


def _mm(v: float) -> str:
    """A size as the user reads it: two significant digits (1.9, 0.98, 3, 11)."""
    return f"{float(f'{float(v):.2g}'):g}"


def local_row(m: Mapping, done: Mapping, fx: Mapping) -> dict | None:
    """VER-shmark8: what the local route made at one mark, as its row of the asks ({applied, met, delivered,
    measured, before_mm, target_mm}): the size there before -> after, a hole's edge count and rings, and whether the
    rest was kept - or the plain words of a mark kept as it was. None when there is nothing measured to say."""
    from meshpipeline.engines.mark_measure import judge
    if done.get("kept"):
        return {"applied": False, "met": None, "delivered": KEPT_WORDS, "at_spot": True}
    before, after = (list(m.get("size_mm") or []) + [None, None])[:2]
    if not done.get("ok") or not before or not after:
        return None
    kind = str(m.get("kind") or done.get("kind") or "")
    typed = float(done["size_mm"]) if kind == "size" and done.get("source") == "typed" and done.get("size_mm") else None
    hr, hm = m.get("hole_round") or [], m.get("hole_mm") or []
    hole = done.get("where") == "hole" and len(hr) == 2 and bool(hr[0]) and bool(hr[1])
    # (at a hole the size there is the spacing along its edge, the elements laid there; else the spot's own size)
    there = float(hm[1]) if hole and len(hm) == 2 and hm[1] else float(after)
    if kind == "size":
        head = f"sized there only: about {_mm(before)} mm -> {_mm(after)} mm at the mark"
        head += f" ({_mm(typed)} mm asked)" if typed else ""
        met = (SIZE_BAND[0] * typed <= there <= SIZE_BAND[1] * typed) if typed else None
    elif kind in ("finer", "coarser"):
        head = f"made {kind} there only: about {_mm(before)} mm -> {_mm(after)} mm at the mark"
        v = judge(before, after, kind)
        met = True if v == "changed" else False if v in ("not_changed", "other_way") else None
    else:
        return None
    if hole:
        n = int(done.get("rings") or WASHER_RINGS)
        each = (f", about {_mm(hm[1])} mm each (was {_mm(hm[0])} mm)" if len(hm) == 2 and hm[0] and hm[1] else "")
        head += (f"; the hole's edge laid again with {int(hr[1])} elements round it (was {int(hr[0])}){each}, "
                 f"{'one ring' if n == 1 else f'{n} rings'} of elements round it")
    out = int(fx.get("changed_outside") or 0)
    if fx.get("rest_kept"):
        total, gone = (list(fx.get("elements") or []) + [0])[0], (list(fx.get("changed") or []) + [0])[0]
        head += f"; the rest of the shell kept exactly as it was ({max(0, int(total) - int(gone)):,} elements)"
    elif out:
        head += f"; {out:,} element{'' if out == 1 else 's'} outside the mark changed too"
    return {"applied": True, "met": met, "delivered": head, "measured": float(after), "before_mm": float(before),
            "at_spot": True, **({"target_mm": typed} if typed else {})}


def local_rows(applied: Mapping | None, fx: Mapping | None) -> int:
    """VER-shmark8 (c05, 11 Dec: the local route made the hole finer, 1.9 -> 0.98 mm, the rest kept - and the row said
    "not applied - a size in one named place is not applied on this shell yet", as the shell's places step never ran):
    each mark's row of the run's asks (applied["requirements"], field "local") set to what the local route made
    there; the met / missed counts follow. How many rows were set. Never raises."""
    try:
        rep = (applied or {}).get("requirements") if isinstance(applied, Mapping) else None
        if not isinstance(rep, dict) or not fx:
            return 0
        by_mark = {m.get("ordinal"): m for m in fx.get("marks") or [] if isinstance(m, Mapping)}
        done_by = {d.get("ordinal"): d for d in fx.get("marks_done") or [] if isinstance(d, Mapping)}
        n = 0
        for r in rep.get("rows") or []:
            if not isinstance(r, dict) or r.get("field") != "local" or not r.get("mark"):
                continue
            k = int(r["mark"])
            got = local_row(by_mark.get(k) or {}, done_by.get(k) or {}, fx) if k in done_by else None
            if got is None:
                continue
            for key in ("measured", "before_mm", "target_mm", "why"):
                r.pop(key, None)
            r.update(got)
            r["excess"] = 0 if r["met"] is not False else 1
            n += 1
        if n:
            rows = [r for r in rep.get("rows") or [] if isinstance(r, Mapping)]
            rep["met"] = sum(1 for r in rows if r.get("met") is True)
            rep["missed"] = sum(1 for r in rows if r.get("met") is False)
        return n
    except Exception:  # noqa: BLE001 - the row as it was, never the run
        logger.warning("shell mark: the marks' rows were not told", exc_info=True)
        return 0


#: VER-shmark4: a size change that reaches less than this share of the way asked (in ratio, log scale) is told as
#: partly done, with how far it got
SHORT_SHARE = 0.75


__all__ = ["BIT_FINER", "COARSER", "FINER", "GROWTH", "MARKS_FILE", "RULE_FACTS",
           "asked_count", "facts", "finish", "hole_at", "holes", "local",
           "not_there", "local_row", "local_rows", "marks_in", "parent_dir", "parent_mesh", "parent_record",
           "prepare", "resolve", "size_at"]
