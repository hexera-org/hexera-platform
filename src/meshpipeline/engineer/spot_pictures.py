# Responsibility: THE SPOT A BUILD STOPPED AT, SEEN (Areen, 22 Dec: Opus comes in where the mesher stops - it is shown the
#   place, not asked to go and look): the whole part with the faces of the spot marked, from the spot's side, then the worst
#   places close up on what the stopped step was given or had made: each as wide as its fault asks, and the worst once wider
#   when it is much smaller than the triangles round it. What is told beside a picture is measured, never a cause.
# Owns: those shots and how wide each is, and finding what a stopped build left, whatever mesher it was (surface_of).
# Boundaries: it draws; it judges nothing. A surface that cannot be read costs its own picture alone.
# Collaborates with: engineer/pictures.py (the drawing), engineer/spot_size.py (the fault's size and lines), engineer/session.py (shown with the stop).
from __future__ import annotations

import math
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import stop_places as PLACES

#: half a close-up's height, in sizes of the fault across: it then fills about a third of the height
FAULT_FILLS = 1.5
#: the same where only a point is known, in sizes of the triangles right there, and the least of the part it is
POINT, LEAST = 4.0, 1e-3
#: a fault this many times smaller than the triangles round it are long is drawn once wider too: halfway, in zoom, between
#: the close one and the whole part
MUCH = 3.0
#: no wider one when the close one took more of the machine than this
SLOW_S = 3.0
#: how a surface is called that a mesher made, not one it was given
MESHED = ("the surface mesh as it stands", "the wall as meshed")


class _Surface:
    """A surface as the pictures read a mesh: points, triangles, the face each is on (0: not known), the element each is of."""

    def __init__(self, X: np.ndarray, T: np.ndarray, of: np.ndarray | None = None):
        self.MX, self.MT, self.MF, self.ME = X, T, np.zeros(len(T), dtype=np.int64), of


def side_of(at: Any, box: Any) -> np.ndarray:
    """The way from the part's middle to the eye that sees a place from its own side."""
    box = np.asarray(box, dtype=float)
    way = np.asarray(at, dtype=float) - (box[:3] + box[3:]) / 2
    way = way / (np.linalg.norm(way) or 1.0) + np.array([0.35, -0.35, 0.3]) * 0.5
    return way / (np.linalg.norm(way) or 1.0)


def shots(scene: Any, spot: Mapping[str, Any], surface: tuple[Any, ...] | None,
          lines: tuple[np.ndarray, list[str]] | None = None) -> tuple[list[bytes], list[dict[str, Any]]]:
    """The whole part from the worst place's side, its faces marked, then the worst of the places Opus is told, close up: one,
    and one more for each doubling of them. A place is drawn on the surface the build left, else on the part's own triangles.
    `lines`: the faults' own (spot_size.lines_of)."""
    from meshpipeline.engineer import pictures as PIC
    from meshpipeline.engineer.scene import view_basis
    places = [dict(p) for p in spot.get("places") or [{"at_mm": p} for p in spot.get("at_mm") or []] if p.get("at_mm")]
    rows = PLACES.told(places)[0]
    if not rows:
        return [], []
    at, box, diag = np.asarray(rows[0]["at_mm"], dtype=float), np.asarray(scene.box, dtype=float), float(scene.diag)
    mid = (box[:3] + box[3:]) / 2
    eye = mid + side_of(at, box) * diag * 2.0
    basis = view_basis({"eye": eye.tolist(), "target": mid.tolist(), "up": [0, 0, 1]}, scene.box)
    basis["source"] = "the whole part from the spot's side"
    named = [f for f in dict.fromkeys(str(f) for r in rows for f in (r.get("faces") or [r.get("face")])) if f[:1] == "F" and f[1:].isdigit()] \
        or [f for f in map(str, spot.get("faces") or []) if f[:1] == "F" and f[1:].isdigit()]
    out = [PIC.render(scene, basis, highlight=named, label=named)]
    X, T, shows, *of = surface if surface is not None and len(surface[1]) else (scene.X, scene.T, "the part's own triangles: the build left no surface")
    seen = _Surface(X, T, *of)
    drawn = (lines[0], "magenta: the " + " and the ".join(lines[1])) if lines is not None and len(lines[0]) else None

    def close_up(at_mm: list[float], reach: float, across: float) -> tuple[bytes, dict[str, Any]]:
        img, info = PIC.closeup(scene, seen, list(at_mm), radius_mm=reach, lines=drawn)
        return img, {**info, "shows": shows, **({"fault_across_mm": across} if across else {})}
    # (a row that tells several places as one stands at the worst of them: that one is drawn, as wide as it is itself)
    P = np.array([p["at_mm"][:3] for p in places], dtype=float)
    for k, r in enumerate(rows[:1 + math.ceil(math.log2(len(rows)))]):
        across = float(places[int(np.linalg.norm(P - np.asarray(r["at_mm"][:3], dtype=float), axis=1).argmin())].get("across_mm") or 0.0)
        close, wide = reaches(X, T, r["at_mm"], across, diag)
        t0 = time.process_time()
        near = close_up(r["at_mm"], close, across)
        took = time.process_time() - t0
        if k == 0 and wide:
            if took <= SLOW_S:
                out.append(close_up(r["at_mm"], wide, across))
            else:
                near[1]["not_drawn"] = f"a wider one of this place: this one took {took:.0f} s"
        out.append(near)
    return [s[0] for s in out], [s[1] for s in out]


def reaches(X: np.ndarray, T: np.ndarray, at_mm: Any, across: float, diag: float) -> tuple[float, float]:
    """How far above and below a place its close-up reaches, mm, and the wider one (0: none is needed): by the fault's own size
    across, and by the triangles right there (the dozen nearest) where only the point is known (0)."""
    from meshpipeline.engineer.pictures import nearest_triangles
    P = X[T[nearest_triangles(X, T, np.asarray(at_mm, float), 12)[0]]]
    side = np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2)
    close = min(FAULT_FILLS * across or max(POINT * float(np.median(side.min(axis=1))), LEAST * diag), diag / 2)
    much = across and float(np.median(side.max(axis=1))) > MUCH * across
    return close, math.sqrt(close * diag / 2) if much else 0.0


def _arrays(f: Path) -> tuple[np.ndarray, np.ndarray]:
    """The triangles of a surface kept as gmsh's own arrays (engineer/spot.arrays, bodyfit/wall_spot.arrays)."""
    with np.load(f, allow_pickle=False) as z:
        tags, X, conn = z["node_tags"], z["xyz"].reshape(-1, 3), z["conn"]
        T = np.concatenate([conn[a:e].reshape(-1, 3) for _i, k, a, e in z["blocks"] if k == 2] or [np.zeros((0, 3), np.int64)])
    order = np.argsort(tags)
    return X, order[np.searchsorted(tags, T, sorter=order)]


def finished(out: Path, spot: Mapping[str, Any]) -> bool:
    """Whether the fault is in a mesh that was made whole, not on the way to one."""
    return bool(spot.get("finished_mesh_kept") or spot.get("kind") in ("cells", "finished")) and (Path(out) / "mesh_facts.npz").is_file()


def surface_of(out: Path, spot: dict[str, Any], step: Any = None) -> tuple[Any, ...] | None:
    """What there is to see at a stop, as (points, triangles, what it is, the element each triangle is of where it is not its
    own): the wall of a mesh made whole, what the step itself says it had (its `surface`), else the surface the build left."""
    if finished(out, spot):
        with np.load(Path(out) / "mesh_facts.npz", allow_pickle=False) as z:
            if "MX" in z.files and len(z["MT"]):
                return z["MX"], z["MT"], "the wall of the finished mesh", z["ME"] if "ME" in z.files else None
    own = getattr(step, "surface", None)
    return own(Path(out), spot) if own is not None else surface_in(out)


def wall_of(out: Path, spot: dict[str, Any], step: Any = None) -> tuple[np.ndarray, np.ndarray] | None:
    """The surface mesh a stopped build had made: its step's own `wall`, else the one it kept. None: it made none."""
    own = getattr(step, "wall", None)
    got = own(Path(out), spot) if own is not None else surface_in(out)
    return got[:2] if got is not None and got[2] in MESHED else None


def surface_in(out: Path) -> tuple[np.ndarray, np.ndarray, str] | None:
    """The surface a stopped build left: the one it had made, else the triangles its mesher was given."""
    from meshpipeline.engineer.spot import SURFACE
    from meshpipeline.engineer.surface_fix import read
    from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
    from meshpipeline.engines.bodyfit.wall_spot import KEPT
    case = Path(out) / "case"
    for f in (Path(out) / SURFACE, case / KEPT):
        if f.is_file():
            return (*_arrays(f), MESHED[0])
    for name in ("lumen_open.vtp", FLUID_BOUNDARY, "input.stl"):
        if (case / name).is_file():
            s = read(case / name)
            return s.P, s.T, "the triangles the mesher was given"
    return None


def pictures(out: Path, scene: Any, spot: dict[str, Any], step: Any = None) -> tuple[list[bytes], list[dict[str, Any]]]:
    """The shots of a stop, whatever step of whatever mesher it was. Of a step that crashed and named no place: the faults of
    the surface it was given, said as those."""
    from meshpipeline.engineer import spot_size as SZ
    try:
        surface = surface_of(out, spot, step)
    except (OSError, ValueError, KeyError):
        surface = None
    given = [] if spot.get("places") or spot.get("at_mm") else list(spot.get("faults_of_that_surface") or [])
    pngs, said = shots(scene, {**spot, "places": given} if given else spot, surface, SZ.lines_of(out))
    if given:
        for info in said[1:]:
            info["mark"] = "the red cross is a fault of the surface it was given; where the step stopped is not known"
    return pngs, said
