# Responsibility: One rework of a built flow mesh made, and checked, on a small mesh of its area with room round it, then put back into the whole mesh: a fix of a hundred cells costs what a hundred cells cost, not what the mesh does.
# Boundaries: what a rework does is engines/bodyfit/local_rework.py's, what a sound mesh is checkMesh's; here is which cells the small mesh takes, what its two checks (before, after) say of the whole mesh, and the whole mesh's files. Anything that cannot be said from the small mesh is made or checked on the whole one.
# Collaborates with: engines/bodyfit/spot_mesh.py (the cut, the way back), engines/polymesh_edit.py (the whole mesh's files), engines/bodyfit/foam_exec.py (checkMesh), engineer/routes/hexcore.py (a rework tried before its build).
"""WHAT THE SMALL MESH'S CHECKS SAY OF THE WHOLE ONE. checkMesh weighs each face and each cell by itself, and the cells
outside the small mesh are the same cells before and after. So a count of the whole mesh is what it was, less the small
mesh's before, plus its after; and its worst figure is what it was, unless the small mesh now holds a worse one. Two things
it cannot say: the worst figure once the cell that had it is gone, and whether a mesh that failed a check still fails it.
Then checkMesh reads the whole mesh, as before."""
from __future__ import annotations

import logging
import os
import shutil
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

SPOT_DIR = "_rework_spot"
#: past this share of the mesh the small one saves nothing: it is cut out, checked twice and put back besides
WHOLE_SHARE = 0.5
#: the figures of checkMesh's record that are counts of cells and faces, and those that are a worst one
COUNTS = ("cells", "faces", "hexahedra", "polyhedra", "prisms", "pyramids", "tetrahedra", "skew_faces",
          "severe_non_ortho_faces")
WORST = ("max_non_ortho", "max_skewness", "max_aspect_ratio")
#: two prints of one figure: checkMesh adds a cell's faces up in the order they are numbered in
SAME_FIGURE = 1e-6
_ASPECT = "Max aspect ratio = "


def box_of(c: dict) -> tuple[np.ndarray, np.ndarray] | None:
    """The box (lowest, highest corner, metres) every cell centre of a rework's area lies in (local_rework.area_cells);
    None for a rework of no place."""
    where = dict(c.get("where") or {})
    if where.get("box") is not None:
        b = np.asarray(where["box"], float).reshape(2, 3)
        return b.min(axis=0) / 1000.0, b.max(axis=0) / 1000.0
    if where.get("point") is not None:
        p, r = np.asarray(where["point"], float), float(where.get("radius_mm") or 0.0)
        return (p - r) / 1000.0, (p + r) / 1000.0
    if c.get("wall_points_mm"):
        w, r = np.asarray(c["wall_points_mm"], float).reshape(-1, 3), float(c.get("reach_mm") or 0.0)
        return (w.min(axis=0) - r) / 1000.0, (w.max(axis=0) + r) / 1000.0
    return None


def aspect_in(log: str) -> float | None:
    """The last worst aspect ratio in checkMesh's log: "Max aspect ratio = N OK.", or, past checkMesh's own bar, the only line it then
    writes: "***High aspect ratio cells found, Max aspect ratio: N, number of cells M". None where it wrote neither (it leaves the
    number out of a mesh with open cells)."""
    for line in reversed(log.splitlines()):
        _, sep, rest = line.partition("Max aspect ratio")
        if sep:
            try:
                return float(rest.lstrip(" =:").split()[0].rstrip(","))
            except (IndexError, ValueError):
                continue
    return None


def _aspect(log: Path) -> float | None:
    try:
        return aspect_in(log.read_text(errors="replace"))
    except OSError:
        return None


def _checked(case: Path, bashrc: str) -> dict:
    """checkMesh of the case, with the worst aspect ratio its log prints."""
    from meshpipeline.engines.bodyfit.foam_exec import check_mesh
    q = dict(check_mesh(case, bashrc=bashrc) or {})
    ar = _aspect(case / "log.checkMesh")
    return {**q, **({"max_aspect_ratio": ar} if ar is not None else {})}


def _sound(q: dict) -> bool:
    return bool(q.get("mesh_ok")) and not q.get("failed_checks") and not q.get("fatal")


def after_of(whole: dict, before: dict, after: dict) -> dict | None:
    """checkMesh's record of the whole mesh, from its record before the change and the small mesh's `before` and `after`;
    None when they cannot say it."""
    if not (_sound(whole) and _sound(before) and _sound(after)):
        return None
    if any(k not in q for q in (before, after) for k in ("cells", "faces")) or not whole.get("faces"):
        return None
    out = {**whole, **{k: int(whole.get(k) or 0) - int(before.get(k) or 0) + int(after.get(k) or 0) for k in COUNTS
                       if k in whole or k in after}}
    if any(out[k] < 0 for k in COUNTS if k in out):
        return None                                              # (a record of another mesh)
    for k in WORST:
        had, b, a = whole.get(k), before.get(k), after.get(k)
        if had is None or b is None or a is None:
            return None
        if float(a) >= float(had) * (1.0 - SAME_FIGURE):
            out[k] = a
        elif float(b) >= float(had) * (1.0 - SAME_FIGURE):
            return None                                          # (the cell that had it is gone: the next worst is anyone's)
    out["skew_fraction"] = out.get("skew_faces", 0) / out["faces"] if out.get("faces") else 0.0
    return out


def _kept_files(pm: Path, keep: Path) -> None:
    """The mesh's files as they are now, under other names: each list is written beside the old one and put in its place,
    so the old one stays whole here without a copy of it. (The boundary is written over: copied.)"""
    shutil.rmtree(keep, ignore_errors=True)
    keep.mkdir(parents=True)
    for f in pm.iterdir():
        if f.is_dir():
            shutil.copytree(f, keep / f.name)
        elif f.name == "boundary":
            shutil.copy2(f, keep / f.name)
        else:
            os.link(f, keep / f.name)


def _put_again(pm: Path, keep: Path) -> None:
    shutil.rmtree(pm, ignore_errors=True)
    os.replace(keep, pm)


def _write(pm: Path, m: dict, M: dict) -> None:
    from meshpipeline.engines import polymesh_edit as PE
    from meshpipeline.engines.bodyfit.hexcore_block import write_boundary
    from meshpipeline.engines.bodyfit.local_rework import STALE
    PE.rewrite(pm, M)
    write_boundary(pm, M["patches"])
    for name in STALE:
        for p in (pm / name, pm / f"{name}.gz"):
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink(missing_ok=True)


def _changed(m: dict, patches: list[dict], S: dict, rec: dict, case: Path) -> dict:
    """The whole mesh with the small one's change in it (spot_mesh.put_back), or - where only points moved - with those
    points: {"points", "moved"}. EdgeReached when the change is not inside."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import spot_mesh as SP
    from meshpipeline.engines.bodyfit.hexcore_block import read_boundary
    R = CM.read(case)
    if R is None:
        raise ValueError("the small mesh could not be read back")
    old, new = rec.get("_made") or (None, None)
    small = S["mesh"]
    if old is not None:
        return SP.put_back(m, patches, S, R, read_boundary(case / "constant" / "polyMesh"), np.asarray(old, bool))
    moved_s = np.any(R["points"] != small["points"], axis=1)
    at = int(small["start"][small["patches"][-1]["startFace"]]) if len(S["cut"]) else len(small["verts"])
    if moved_s[small["verts"][at:]].any():
        raise SP.EdgeReached("a point of a cut face moved")
    X, moved = m["points"].copy(), np.zeros(len(m["points"]), bool)
    X[S["points"][moved_s]] = R["points"][moved_s]
    moved[S["points"][moved_s]] = True
    made = np.zeros(int(m["n_cells"]), bool)
    made[S["cells"][np.asarray(new, bool)]] = True
    return {"points": X, "moved": moved, "made": made}


def _laid(ws: Path, at: Path, S: dict) -> tuple[Path, Path]:
    """The small mesh as two cases under `at`, with the case `ws`'s settings: the one a rework changes, and the one before."""
    from meshpipeline.engines.bodyfit.local_rework import write
    case, base = at / SPOT_DIR / "case", at / SPOT_DIR / "before"
    shutil.rmtree(at / SPOT_DIR, ignore_errors=True)
    for d in (case, base):
        (d / "constant" / "polyMesh").mkdir(parents=True)
        shutil.copytree(ws / "system", d / "system")
        write(d / "constant" / "polyMesh", S["mesh"])
    return case, base


def _of_the_whole(rec: dict, m: dict, S: dict, said: dict) -> None:
    """The record of a rework of the small mesh, its counts and its worst face before as the whole mesh has them."""
    outside = int(m["n_cells"]) - int(S["mesh"]["n_cells"])
    for side in ("before", "after"):
        if (rec.get(side) or {}).get("cells"):
            rec[side]["cells"] = int(rec[side]["cells"]) + outside
    for k in ("kept_cells_before", "kept_cells_after"):
        if (rec.get("outside") or {}).get(k) is not None:
            rec["outside"][k] = int(rec["outside"][k]) + outside
    if rec.get("before") and said.get("max_non_ortho") is not None:
        rec["before"]["worst_non_ortho"] = round(float(said["max_non_ortho"]), 3)


def _try(ws: Path, m: dict, patches: list[dict], S: dict, c: dict, said: dict, *, limit_deg: float, bashrc: str,
         tried: Path | None = None) -> tuple[dict, dict | None] | None:
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines import polymesh_edit as PE
    from meshpipeline.engines.bodyfit import local_rework as LR
    from meshpipeline.engines.bodyfit import spot_mesh as SP
    pm = ws / "constant" / "polyMesh"
    case, base = _laid(ws, ws, S)
    with ThreadPoolExecutor(1) as pool:                          # (its first check while the rework is worked out)
        first = pool.submit(_checked, base, bashrc)
        rec = LR.run_one(case, c, limit_deg=limit_deg) if tried is None else LR.use_tried(case, tried)
        before = first.result()
    if rec.pop("_edge", False):
        raise SP.EdgeReached("the area takes in cells at the cut")
    _of_the_whole(rec, m, S, said)
    if not rec.get("changed"):                                   # (a tool that broke breaks on the whole mesh too: it is told)
        return rec, None
    if not before.get("cells"):
        return None                                              # (no checkMesh here: the whole mesh's own way says so)
    after = _checked(case, bashrc)
    new = LR._new_errors(before, after)
    if new:
        LR.stopped(rec, "check_failed", f"checkMesh found what it did not before ({new}), so it was undone")
        return rec, None
    M = _changed(m, patches, S, rec, case)
    q = after_of(said, before, after)
    keep = ws / SPOT_DIR / "keep"
    _kept_files(pm, keep)
    try:
        if "moved" in M:
            PE.move_points(pm, M["points"], M["moved"], 17)
            CM.hold(pm, {**m, "points": M["points"], "_kept": {}})
        else:
            _write(pm, m, M)
            CM.hold(pm, M)
        if q is None:
            q = _checked(ws, bashrc)
            new = LR._new_errors(said, q) if q.get("cells") else LR.NO_CHECK
            if new:
                _put_again(pm, keep)
                LR.stopped(rec, "check_failed", f"checkMesh found what it did not before ({new}), so it was undone")
                return rec, None
        else:
            # (the one figure the record has from the log alone: aspect_in reads the last)
            with (ws / "log.checkMesh").open("a", encoding="utf-8") as fh:
                fh.write(f"\nThe cells round the change checked by themselves: {_ASPECT}{q['max_aspect_ratio']} OK.\n")
    except BaseException:
        if keep.is_dir():
            _put_again(pm, keep)
        raise
    rec["after"]["worst_non_ortho"] = round(float(q.get("max_non_ortho") or 0.0), 3)
    rec["_made"] = (None, M["made"]) if "moved" in M else (M["gone"], M["made"])
    return rec, q


def _read(ws: Path, c: dict, said: dict) -> tuple[dict, list[dict], Any, dict] | None:
    """The mesh of the case `ws`, its patches, the box of the rework `c` in it (several places, one by one) and its
    record; None when the rework has no place, or the record is not this mesh's: it is made on the whole mesh then."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import spot_script as SS
    from meshpipeline.engines.bodyfit.hexcore_block import read_boundary
    many = c.get("tool") == SS.TOOL or (c.get("where") or {}).get("places")
    at: Any = SS.places_of(c) if many and SS.places_of(c) else box_of(c)
    if at is None or not said.get("cells") or not (ws / "system").is_dir():
        return None
    m = CM.read(ws)
    if m is None or int(said["cells"]) != int(m["n_cells"]):
        return None
    if said.get("max_aspect_ratio") is None:
        said = {**said, "max_aspect_ratio": _aspect(ws / "log.checkMesh")}
    return m, read_boundary(ws / "constant" / "polyMesh"), at, said


def _in_room(m: dict, patches: list[dict], at: Any, room: float,
             do: Callable[[dict, float], Any]) -> Any:
    """`do` with the small mesh of the area and the room round it, and again with twice the room as often as what it did
    reached the cut; None once the small mesh saves nothing."""
    from meshpipeline.engines.bodyfit import spot_mesh as SP
    from meshpipeline.engines.bodyfit import spot_script as SS
    while True:
        cells = SS.with_room(m, at, room) if isinstance(at, list) else SP.with_room(m, at[0], at[1], room)
        if int(cells.sum()) > WHOLE_SHARE * int(m["n_cells"]):
            return None
        try:
            return do(SP.take(m, patches, cells), room)
        except SP.EdgeReached as why:
            logger.info("local rework: %s; twice the room round the area", why)
            room *= 2.0


def try_out(ws: Path, c: dict, said: dict, out: Path, keep: Path, *, limit_deg: float) -> dict | None:
    """The rework `c` made on a small mesh in the folder `out`, the case `ws` (whose record is `said`) left as it is: its
    record, but for what only checkMesh says, and what it made kept in `keep` for the build that puts it on the mesh
    (on_spot's `tried`). None when it has to be tried on the whole mesh."""
    from meshpipeline.engines.bodyfit import local_rework as LR
    from meshpipeline.engines.bodyfit import spot_mesh as SP
    ws = Path(ws)

    def once(S: dict, room: float) -> dict | None:
        case, base = _laid(ws, out, S)
        rec = LR.run_one(case, c, limit_deg=limit_deg)
        if rec.pop("_edge", False):
            raise SP.EdgeReached("the area takes in cells at the cut")
        if rec.get("changed"):
            _changed(m, patches, S, rec, case)                   # (whether the change stays inside)
            LR.keep_tried(case, base / "constant" / "polyMesh", keep, rec, room)
        _of_the_whole(rec, m, S, said)
        (rec.get("after") or {}).pop("worst_non_ortho", None)
        return rec
    try:
        read = _read(ws, c, said)
        if read is None:
            return None
        m, patches, at, said = read
        return _in_room(m, patches, at, SP.ROOM_CELLS, once)
    except Exception:  # noqa: BLE001 - the small mesh is a shorter way, never a condition
        logger.warning("local rework: not tried on a small mesh; tried on the whole one", exc_info=True)
        return None
    finally:
        shutil.rmtree(out / SPOT_DIR, ignore_errors=True)


def on_spot(ws: Path, c: dict, said: dict, *, limit_deg: float, bashrc: str, tried: Path | None = None,
            ) -> tuple[dict, dict | None] | None:
    """The rework `c` made on a small mesh and put back into the mesh of the case `ws`, whose record is `said`: (its
    record, as local_rework.run_one gives it; checkMesh's record of the mesh after it, None when nothing changed). One
    `tried` on this mesh before (try_out) is not worked out again. None when it has to be made on the whole mesh, which is
    then as it was."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import local_rework as LR
    from meshpipeline.engines.bodyfit import spot_mesh as SP
    t0 = time.monotonic()
    ws, was = Path(ws), LR.tried_room(tried)
    try:
        read = _read(ws, c, said) if was != 0 else None          # (tried on the whole mesh: put on that)
        if read is None:
            return None
        m, patches, at, said = read
        got = _in_room(m, patches, at, was or SP.ROOM_CELLS, lambda S, room: _try(
            ws, m, patches, S, c, said, limit_deg=limit_deg, bashrc=bashrc, tried=tried if room == was else None))
        if got is not None:
            if was is None:
                got[0]["seconds"] = round(time.monotonic() - t0, 2)
            if got[1] is None:
                CM.hold(ws / "constant" / "polyMesh", m)
        return got
    except Exception:  # noqa: BLE001 - the small mesh is a shorter way, never a condition: the whole mesh's own is next
        logger.warning("local rework: not made on a small mesh; made on the whole one", exc_info=True)
        return None
    finally:
        shutil.rmtree(ws / SPOT_DIR, ignore_errors=True)
