# Responsibility: THE SPOT A BUILD STOPPED AT, SEEN (Areen, 22 Dec: Opus comes in where the mesher stops - it is shown the
#   place, not asked to go and look): the whole part with the faces of the spot marked, from the spot's side, and the
#   surface the stopped step was given or had made, close up at its worst place.
# Owns: those two shots, and finding the surface a stopped build left, whatever mesher it was.
# Boundaries: it draws; it judges nothing. A surface that cannot be read costs its own picture alone.
# Collaborates with: engineer/pictures.py (the drawing), engineer/session.py (shown with the stop).
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

#: with no size known at the place, the close-up is this share of the part across
CLOSE = 0.05


class _Surface:
    """A surface as the pictures read a mesh: points, triangles, the face each is on (0: not known)."""

    def __init__(self, X: np.ndarray, T: np.ndarray):
        self.MX, self.MT, self.MF = X, T, np.zeros(len(T), dtype=np.int64)


def shots(scene: Any, faces: list[str], at: Any, surface: tuple[np.ndarray, np.ndarray, str] | None,
          reach_mm: float) -> tuple[list[bytes], list[dict[str, Any]]]:
    from meshpipeline.engineer import pictures as PIC
    from meshpipeline.engineer.scene import view_basis
    at, box = np.asarray(at, dtype=float), np.asarray(scene.box, dtype=float)
    mid = (box[:3] + box[3:]) / 2
    way = at - mid
    way = way / (np.linalg.norm(way) or 1.0) + np.array([0.35, -0.35, 0.3]) * 0.5
    eye = mid + way / (np.linalg.norm(way) or 1.0) * float(scene.diag) * 2.0
    basis = view_basis({"eye": eye.tolist(), "target": mid.tolist(), "up": [0, 0, 1]}, scene.box)
    basis["source"] = "the whole part from the spot's side"
    named = [f for f in faces if f.startswith("F")]
    out = [PIC.render(scene, basis, highlight=named, label=named)]
    if surface is not None and len(surface[1]):
        img, info = PIC.closeup(scene, _Surface(*surface[:2]), at.tolist(), radius_mm=reach_mm or CLOSE * float(scene.diag))
        out.append((img, {**info, "shows": surface[2]}))
    return [s[0] for s in out], [s[1] for s in out]


def _arrays(f: Path) -> tuple[np.ndarray, np.ndarray]:
    """The triangles of a surface kept as gmsh's own arrays (engineer/spot.arrays, bodyfit/wall_spot.arrays)."""
    with np.load(f, allow_pickle=False) as z:
        tags, X, conn = z["node_tags"], z["xyz"].reshape(-1, 3), z["conn"]
        T = np.concatenate([conn[a:e].reshape(-1, 3) for _i, k, a, e in z["blocks"] if k == 2] or [np.zeros((0, 3), np.int64)])
    order = np.argsort(tags)
    return X, order[np.searchsorted(tags, T, sorter=order)]


def surface_in(out: Path) -> tuple[np.ndarray, np.ndarray, str] | None:
    """The surface a stopped build left: the one it had made, else the triangles its mesher was given."""
    from meshpipeline.engineer.spot import SURFACE
    from meshpipeline.engineer.surface_fix import read
    from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
    from meshpipeline.engines.bodyfit.wall_spot import KEPT
    case = Path(out) / "case"
    for f in (Path(out) / SURFACE, case / KEPT):
        if f.is_file():
            return (*_arrays(f), "the surface mesh as it stands")
    for name in ("lumen_open.vtp", FLUID_BOUNDARY, "input.stl"):
        if (case / name).is_file():
            s = read(case / name)
            return s.P, s.T, "the triangles the mesher was given"
    return None


def pictures(out: Path, scene: Any, spot: dict[str, Any]) -> tuple[list[bytes], list[dict[str, Any]]]:
    """The shots of a stop whose step draws none of its own."""
    at = (spot.get("at_mm") or [None])[0]
    if at is None:
        return [], []
    rows = spot.get("places") or [{}]
    reach = 1.5 * max(float(rows[0].get("across_mm") or 0.0), 4.0 * float(spot.get("triangles_there_mm")
                                                                        or spot.get("wall_cell_there_mm")
                                                                        or spot.get("wall_cell_asked_mm") or 0.0))
    try:
        surface = surface_in(out)
    except (OSError, ValueError, KeyError):
        surface = None
    return shots(scene, list(spot.get("faces") or []), at, surface, reach)
