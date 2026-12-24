# Responsibility: The layer cells that stand on each wall face of a finished flow mesh, known again after the mesh was changed at a place.
# Boundaries: says which cells are the ones the mesh before had; it counts and measures nothing (engines/layer_census does, on the mesh as it is now) and runs no mesher.
# Collaborates with: engines/layer_census (counts by it), engines/bodyfit/local_rework.run_reworks (writes it: every change of a finished flow mesh goes through there).
"""A LAYER CELL STAYS ONE WHEN ITS CORNERS MOVE. The count tells layers by how each cell goes on from the one below, and a wall
moved at a place changes that though the cells are the same: on a block whose bump Opus put back, all three layers stood on
the 48 faces there, 2.80 to 3.24 mm together, and the user read "only 1 or 2 layers, 0.794 mm" (22 Dec).

So the cells the count found on each wall face before the change are looked for in the mesh after it. A cell the change left
alone is itself. One that was taken out and put in again on the same corners, moved or not, is itself too. Any other is
new, and is counted as on any mesh. Nothing here is near enough or probable: a corner is the same by its number, or by
being where the change says it went."""
from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: beside the case, on a finished mesh that was changed: the wall faces that were there before, each one's layer cells
FILE = "wall_stacks.npz"


def _spans(start: np.ndarray, size: np.ndarray) -> np.ndarray:
    """The rows start[0] .. start[0] + size[0] - 1, then the next's."""
    end = np.cumsum(size)
    return np.repeat(start - (end - size), size) + np.arange(int(end[-1]) if len(end) else 0)


def _of_faces(m: dict, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The corners of each of `faces`, in the order of their numbers: (all of them end to end, how many each has)."""
    size = np.asarray(m["size"], np.int64)[faces]
    of, v = np.repeat(np.arange(len(faces)), size), np.asarray(m["verts"], np.int64)[_spans(np.asarray(m["start"], np.int64)[faces], size)]
    return v[np.lexsort((v, of))], size


def _of_cells(m: dict, cells: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The same of each of `cells`."""
    from meshpipeline.engines.cfd_cell_measures import cell_faces
    at, faces = cell_faces(m)
    n = at[cells + 1] - at[cells]
    f, of = faces[_spans(at[cells], n)], np.repeat(np.arange(len(cells)), n)
    size = np.asarray(m["size"], np.int64)[f]
    v = np.asarray(m["verts"], np.int64)[_spans(np.asarray(m["start"], np.int64)[f], size)]
    pairs = np.unique(np.stack([np.repeat(of, size), v], axis=1), axis=0) if len(v) else np.zeros((0, 2), np.int64)
    return pairs[:, 1], np.bincount(pairs[:, 0], minlength=len(cells))


def _same(old: tuple[np.ndarray, np.ndarray], to: np.ndarray, new: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    """For each of the `old` groups of corners, which of the `new` has the same ones, every corner where `to` says it is now
    (-1: gone); -1 for none."""
    out = np.full(len(old[1]), -1, np.int64)
    by: dict[bytes, int] = {}
    end = np.cumsum(new[1])
    for k, (e, n) in enumerate(zip(end.tolist(), new[1].tolist(), strict=True)):
        by[new[0][e - n:e].tobytes()] = k
    v, end = to[old[0]].astype(new[0].dtype), np.cumsum(old[1])
    for k, (e, n) in enumerate(zip(end.tolist(), old[1].tolist(), strict=True)):
        out[k] = by.get(np.sort(v[e - n:e]).tobytes(), -1)
    return out


def before(polymesh: Path, asked: int) -> dict[str, Any] | None:
    """What is on the walls of the mesh in `polymesh` before it is changed: each wall face, its layer cells from the wall out
    as the count finds them against the layers `asked`, and the corners of both. None when none were asked, or the mesh
    cannot be counted by its cells."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines import layer_census as LC
    from meshpipeline.engines import layer_walls as LW
    m = CM.read_polymesh(Path(polymesh)) if asked > 0 else None
    if m is None or LC.too_big_to_walk(int(m["n_cells"])) or not len(walls := LW.wall_faces(Path(polymesh))):
        return None
    stacks = LC.columns(m, walls, asked, Path(polymesh))
    if stacks is None:
        return None
    walls, stacks = walls[has := stacks[:, 0] >= 0], stacks[has]
    cells = np.unique(stacks[stacks >= 0])
    return {"points": m["points"], "n_cells": int(m["n_cells"]), "n_faces": len(m["owner"]), "ids": walls, "stacks": stacks,
            "of_ids": _of_faces(m, walls), "cells": cells, "of_cells": _of_cells(m, cells)}


def _points_now(was: np.ndarray, now: np.ndarray, moved: Sequence[np.ndarray] | None) -> np.ndarray:
    """Where each point of the mesh before is in the list of the one after, -1 where it is gone. `moved`: the points the
    change moved, as (where they were, where they are)."""
    from meshpipeline.engines.bodyfit.spot_mesh import _same_points
    if moved is not None and len(moved[0]):
        at = _same_points(was, moved[0])
        was = was.copy()
        was[at[at >= 0]] = np.asarray(moved[1])[at >= 0]
    of = _same_points(was, now)
    out = np.full(len(was), -1, np.int64)
    out[of[of >= 0]] = np.flatnonzero(of >= 0)
    return out


def after(was: dict[str, Any], polymesh: Path, gone: np.ndarray | None, moved: Sequence[np.ndarray] | None) -> dict[str, Any] | None:
    """`was` (before), on the mesh now in `polymesh`. `gone`: the cells taken out of it - the mesh holds the others in their
    order, then the new ones -, None where the change moved points and nothing else. Only the faces and cells that are
    themselves again are in it."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines import layer_walls as LW
    m = CM.read_polymesh(Path(polymesh))
    if m is None or len(was["points"]) == 0:
        return None
    if gone is None:
        return {**was, "points": m["points"]}
    to = _points_now(was["points"], m["points"], moved)
    kept = np.cumsum(~gone) - 1
    out = gone[was["cells"]]
    cell = np.where(out, -1, kept[was["cells"]])
    first = int(kept[-1]) + 1
    if out.any() and int(m["n_cells"]) > first:
        flat, n = was["of_cells"]
        mine = np.repeat(out, n)
        again = _same((flat[mine], n[out]), to, _of_cells(m, first + np.arange(int(m["n_cells"]) - first)))
        cell[out] = np.where(again >= 0, first + again, -1)
    walls = LW.wall_faces(Path(polymesh))
    on = _same(was["of_ids"], to, _of_faces(m, walls))
    stacks = np.full(len(kept) + 1, -1, np.int64)                    # (its last row: no cell)
    stacks[was["cells"]] = cell
    order = np.flatnonzero(on >= 0)[np.argsort(on[on >= 0])]
    ids, stacks = walls[on[order]], stacks[was["stacks"][order]]
    cells = np.unique(stacks[stacks >= 0])
    return {"points": m["points"], "n_cells": int(m["n_cells"]), "n_faces": len(m["owner"]), "ids": ids, "stacks": stacks,
            "of_ids": _of_faces(m, ids), "cells": cells, "of_cells": _of_cells(m, cells)}


def keep(case: Path, now: dict[str, Any] | None) -> None:
    """`now` beside the case of the changed mesh, for every count of it; what was there of the mesh before is out."""
    (Path(case) / FILE).unlink(missing_ok=True)
    if now is not None:
        np.savez_compressed(Path(case) / FILE, ids=now["ids"], stacks=now["stacks"].astype(np.int32),
                            mesh=np.array([now["n_cells"], now["n_faces"]]))


def known(polymesh: Path | None, owner: np.ndarray, n_cells: int, wall: np.ndarray) -> np.ndarray | None:
    """The cells known to be layers on each face of `wall` (-1: no more), on a mesh that was changed; None with no record beside
    its case, or one of another mesh."""
    if polymesh is None or Path(polymesh).parent.name != "constant":
        return None
    try:
        with np.load(Path(polymesh).parents[1] / FILE) as z:
            ids, stacks, mesh = z["ids"], z["stacks"].astype(np.int64), z["mesh"]
    except (OSError, ValueError, KeyError):
        return None
    if not len(ids) or mesh.tolist() != [n_cells, len(owner)] or np.any((stacks[:, 0] >= 0) & (owner[ids] != stacks[:, 0])):
        return None
    row = np.minimum(np.searchsorted(ids, wall), len(ids) - 1)
    return np.where((ids[row] == wall)[:, None], stacks[row], -1)


__all__ = ["FILE", "after", "before", "keep", "known"]
