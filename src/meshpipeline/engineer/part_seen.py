# Responsibility: THE PART AS IT LIES IN THE FILE, FOR OPUS TO READ (Areen, 23 Dec: "when you plugged in the CAD file, Opus would
#   sort of take a picture of it, and based off of that, it would set everything"): one sheet with the whole part from its six sides
#   and two corners, every panel with the file's own axes, and what was measured of its six ends and its mirror planes.
# Owns: which sides are drawn, the axes in each, and the plain lines of what was measured.
# Boundaries: triangles in mm in, one PNG and lines of facts out. It names no part and proposes nothing: every side is measured the
#   same way and said the same way, and which way is up, where the flow comes from and what the part stands on are Opus's to say
#   (engineer/flow_setup).
# Collaborates with: engineer/pictures.py (Canvas), engineer/scene.py (view_basis), engineer/ws_tools/stage_flow.py (hands them to
#   Opus once, with its plan's own turn).
from __future__ import annotations

from typing import Any

import numpy as np

from meshpipeline.engineer.pictures import Canvas, _text, png
from meshpipeline.engineer.scene import view_basis

#: (the panel's name, from where it is looked at, which axis points up in the picture, the axis it is cut open across)
PANELS = (("FROM +X", (1, 0, 0), (0, 0, 1), None), ("FROM -X", (-1, 0, 0), (0, 0, 1), None),
          ("FROM +Y", (0, 1, 0), (0, 0, 1), None), ("FROM -Y", (0, -1, 0), (0, 0, 1), None),
          ("FROM +Z", (0, 0, 1), (0, 1, 0), None), ("FROM -Z", (0, 0, -1), (0, 1, 0), None),
          ("CORNER +X -Y +Z", (1, -1, 0.8), (0, 0, 1), None), ("CORNER -X +Y -Z", (-1, 1, -0.8), (0, 0, 1), None),
          ("CUT AT THE MIDDLE X", (1, 0, 0), (0, 0, 1), 0), ("CUT AT THE MIDDLE Y", (0, -1, 0), (0, 0, 1), 1),
          ("CUT AT THE MIDDLE Z", (0, 0, 1), (0, 1, 0), 2), ("CORNER -X -Y +Z", (-1, -1, 0.8), (0, 0, 1), None))
COLUMNS, PANEL = 4, (390, 292)                # (1,560 across: the widest a picture is read at without being made smaller)
BODY, INSIDE, EDGE = (188, 200, 216), (150, 118, 96), (70, 80, 95)
AXES = {"x": (200, 40, 40), "y": (30, 130, 50), "z": (40, 80, 210)}
#: past this many triangles the part is drawn as points on its surface, as many whatever its size, and its edges are read off the
#: picture's own depth (a triangle at a time, a part of a million took 39 s)
POINTS_FROM, POINTS = 20_000, 260_000
#: an end of the part is what lies within this share of its size there; a face lies on it within FLAT_AT of the part's size
END, FLAT_AT = 0.02, 0.004
#: the ends' places are found on a grid of this many cells a side, and this many are told with their place
GRID, TOLD = 96, 6


def sheet(tris_mm: Any) -> bytes:
    """The PNG: the whole part from its six sides and three corners, and cut open across its middle three ways, each panel named, with
    the file's axes in it."""
    from meshpipeline.engineer.opening_pictures import _feature_lines, clip
    T = np.asarray(tris_mm, float).reshape(-1, 3, 3)
    X = T.reshape(-1, 3)
    box = [*X.min(axis=0), *X.max(axis=0)]
    centre = (np.asarray(box[:3]) + np.asarray(box[3:])) / 2
    diag = float(np.linalg.norm(np.subtract(box[3:], box[:3]))) or 1.0
    corners = np.array([[box[3 * ((i >> k) & 1) + k] for k in range(3)] for i in range(8)])
    cloud = _points(T) if len(T) > POINTS_FROM else None
    edges = None if cloud is not None else _feature_lines(T)
    out = []
    for name, way, up, cut in PANELS:
        d = np.asarray(way, float) / np.linalg.norm(way)
        basis = view_basis({"eye": list(centre + d * 2 * diag), "target": list(centre), "up": list(up)}, box)
        cv = Canvas(basis, corners, *PANEL)
        cv.scale *= 0.86                                    # (room for the name and the axes)
        if cloud is not None:
            P, N = cloud
            on = slice(None) if cut is None else (P - centre) @ d <= 0
            _dots(cv, P[on], N[on], diag, cut is not None)
        elif edges is not None:
            shown = T if cut is None else clip(T, centre, d)
            n = np.cross(shown[:, 1] - shown[:, 0], shown[:, 2] - shown[:, 0])
            colour = np.where(((n @ basis["forward"]) > 0)[:, None] & (cut is not None), np.array(INSIDE, float), np.array(BODY, float))
            cv.triangles(shown.reshape(-1, 3), np.arange(3 * len(shown)).reshape(-1, 3), colour, np.full(len(shown), -1))
            on = slice(None) if cut is None else ((edges[0] - centre) @ d <= 1e-9) & ((edges[1] - centre) @ d <= 1e-9)
            if len(edges[0][on]):
                cv.lines(edges[0][on], edges[1][on], np.array(EDGE), tol=0.002 * diag)
        _axes(cv, basis)
        cv.text(name, 8 + 6 * len(name), 14)
        cv.img[[0, -1]] = cv.img[:, [0, -1]] = (150, 155, 165)
        out.append(cv.img)
    rows = [np.concatenate(out[i:i + COLUMNS], axis=1) for i in range(0, len(out), COLUMNS)]
    return png(np.concatenate(rows, axis=0))


def _points(T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Points spread over the surface by its area, and the surface's own direction at each (the same every time)."""
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    two = np.linalg.norm(n, axis=1)
    P, i = _on(T, two / 2, POINTS)
    return P, (n / np.maximum(two, 1e-30)[:, None])[i]


def _dots(cv: Canvas, P: np.ndarray, N: np.ndarray, diag: float, cut: bool) -> None:
    """The surface as its points, the nearest on top, with a line wherever one thing stands in front of another. `cut`: the part is
    cut open, and the inside of its walls is seen."""
    if not len(P):
        return
    q = cv.project(P).astype(np.float32)
    x, y = q[:, 0].astype(np.int64), q[:, 1].astype(np.int64)
    facing = (N @ cv.b["forward"]).astype(np.float32)
    back = np.argsort(-q[:, 2])                             # (the far ones first: the last written stays)
    at = (y * cv.w + x)[back]
    top = np.full(cv.w * cv.h, -1, dtype=np.int64)
    on = (x[back] >= 0) & (x[back] < cv.w) & (y[back] >= 0) & (y[back] < cv.h)
    top[at[on]] = back[on]
    top = top.reshape(cv.h, cv.w)
    z = np.where(top >= 0, q[top, 2], np.inf)
    for step in ((0, 1), (1, 0), (1, 1)):                   # (a point covers the pixels beside it: no holes between them)
        moved, z2 = np.roll(top, step, (0, 1)), np.roll(z, step, (0, 1))
        nearer = z2 < z
        top, z = np.where(nearer, moved, top), np.where(nearer, z2, z)
    seen = top >= 0
    f = facing[top[seen]]
    of = np.where((f > 0)[:, None] & cut, np.array(INSIDE, float), np.array(BODY, float))
    cv.img[seen] = (of * (0.45 + 0.55 * np.abs(f))[:, None]).astype(np.uint8)
    cv.z = z
    z = np.where(np.isfinite(cv.z), cv.z, cv.z[np.isfinite(cv.z)].max() + diag if np.isfinite(cv.z).any() else 0.0)
    edge = np.zeros_like(z, dtype=bool)
    edge[:, 1:] |= np.abs(z[:, 1:] - z[:, :-1]) > 0.02 * diag
    edge[1:] |= np.abs(z[1:] - z[:-1]) > 0.02 * diag
    cv.img[edge] = EDGE


def _axes(cv: Canvas, basis: dict[str, Any]) -> None:
    """The file's axes in the panel's corner, each with its name at the end it points to."""
    x0, y0, long = 66, cv.h - 56, 30                        # (room for a name to the left of it and under it)
    for k, name in enumerate("xyz"):
        right, up = float(np.eye(3)[k] @ basis["right"]), float(np.eye(3)[k] @ basis["up"])
        if abs(right) + abs(up) < 0.05:                     # (it points at the eye, or away from it)
            continue
        at = np.linspace(0, 1, 2 * long)
        px, py = (x0 + at * long * right).astype(int), (y0 - at * long * up).astype(int)
        for ox in (0, 1):
            for oy in (0, 1):
                cv.img[np.clip(py + oy, 0, cv.h - 1), np.clip(px + ox, 0, cv.w - 1)] = AXES[name]
        _text(cv.img, f"+{name.upper()}", int(x0 + 1.5 * long * right), int(y0 - 1.5 * long * up), colour=AXES[name])


def ends(tris_mm: Any, sample: int = 200_000) -> dict[str, dict[str, Any]]:
    """What is at each of the part's six ends, all measured the same way: {"-x": {"flat": the share of that side of its box a flat
    face lying on it covers, "places": how many separate places reach it, "at": [{"at_mm", "size_mm"}]}, ...}."""
    from scipy import ndimage
    T = np.asarray(tris_mm, float).reshape(-1, 3, 3)
    lo, hi = T.reshape(-1, 3).min(axis=0), T.reshape(-1, 3).max(axis=0)
    size = np.maximum(hi - lo, 1e-12)
    diag = float(np.linalg.norm(size))
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    area = np.linalg.norm(n, axis=1) / 2
    flat_n = np.abs(n) / np.maximum(2 * area, 1e-30)[:, None]
    P = _on(T, area, sample)[0]
    out: dict[str, dict[str, Any]] = {}
    for k in range(3):
        a, b = [j for j in range(3) if j != k]
        side = float(size[a] * size[b])
        square = np.flatnonzero(flat_n[:, k] > 0.995)
        for sign, plane in (("-", lo[k]), ("+", hi[k])):
            lies = square[np.abs(T[square, :, k] - plane).max(axis=1) < FLAT_AT * diag]
            near = P[np.abs(P[:, k] - plane) <= END * size[k]]
            grid = np.zeros((GRID, GRID), dtype=bool)
            ij = np.clip(((near[:, [a, b]] - lo[[a, b]]) / size[[a, b]] * GRID).astype(int), 0, GRID - 1)
            grid[ij[:, 0], ij[:, 1]] = True
            label, many = ndimage.label(ndimage.binary_closing(np.pad(grid, 2), iterations=1)[2:-2, 2:-2], np.ones((3, 3)))
            boxes = sorted(ndimage.find_objects(label), key=lambda s: -(s[0].stop - s[0].start) * (s[1].stop - s[1].start))
            at = []
            for s in boxes[:TOLD]:
                mid, wide = [0.0] * 3, [0.0] * 3
                mid[k] = float(plane)
                for j, c in ((a, s[0]), (b, s[1])):
                    mid[j], wide[j] = float(lo[j] + (c.start + c.stop) / 2 / GRID * size[j]), float((c.stop - c.start) / GRID * size[j])
                at.append({"at_mm": mid, "size_mm": wide})
            out[sign + "xyz"[k]] = {"flat": float(area[lies].sum()) / max(side, 1e-30), "places": int(many), "at": at}
    return out


def _on(T: np.ndarray, area: np.ndarray, most: int) -> tuple[np.ndarray, np.ndarray]:
    """(points on the surface, the triangle each is on): corners of it, and as many inside its triangles as their area asks for."""
    rng = np.random.default_rng(0)
    c = rng.integers(0, 3 * len(T), most // 5) if 3 * len(T) > most // 5 else np.arange(3 * len(T))
    corners = T.reshape(-1, 3)[c]
    if not area.sum():
        return corners, c // 3
    i = rng.choice(len(T), most, p=area / area.sum())
    u, v = rng.random((2, most))
    over = u + v > 1
    u[over], v[over] = 1 - u[over], 1 - v[over]
    t = T[i]
    return np.concatenate([corners, t[:, 0] + u[:, None] * (t[:, 1] - t[:, 0]) + v[:, None] * (t[:, 2] - t[:, 0])]), np.concatenate([c // 3, i])


def _n(v: float) -> str:
    return f"{v:.3g}" if abs(v) < 1000 else f"{v:.0f}"


def lines(tris_mm: Any, symmetry: dict[str, Any] | None = None) -> str:
    """What was measured of how the part lies, one short line for each: its box, its six ends, its mirror planes and turns
    (`symmetry`: cad/flow_reading's, when it was read)."""
    T = np.asarray(tris_mm, float).reshape(-1, 3, 3)
    lo, hi = T.reshape(-1, 3).min(axis=0), T.reshape(-1, 3).max(axis=0)
    said = ["its box: " + ", ".join(f"{a} {_n(lo[k])} to {_n(hi[k])} mm ({_n(hi[k] - lo[k])} long)" for k, a in enumerate("xyz"))]
    for end, e in ends(T).items():
        k = "xyz".index(end[1])
        where = "; ".join(" by ".join(f"{_n(p['size_mm'][j])}" for j in range(3) if j != k) + " mm at " + ", ".join(
            f"{'xyz'[j]} {_n(p['at_mm'][j])}" for j in range(3) if j != k) for p in e["at"])
        more = f" and {e['places'] - len(e['at'])} smaller" if e["places"] > len(e["at"]) else ""
        said.append(f"its {end} end: {e['places']} separate place{' reaches' if e['places'] == 1 else 's reach'} it ({where}{more}), and flat "
                    f"faces lying on it cover {e['flat']:.0%} of that side")
    s = symmetry or {}
    if mirror := [a for a, m in zip("xyz", s.get("mirror") or (), strict=False) if m]:
        said.append("mirrored across the plane square to " + " and across the one square to ".join(mirror))
    elif s:
        said.append("mirrored across no plane square to an axis")
    if tilted := [f"{t:g} degrees from the one square to {a}" for a, t in zip("xyz", s.get("turned") or (), strict=False) if t]:
        said.append("mirrored across a plane turned " + " and across one turned ".join(tilted))
    if turned := [f"any angle about {a}" for a, r in zip("xyz", s.get("revolution") or (), strict=False) if r] + [
            f"1/{o} of a turn about {a}" for a, o in zip("xyz", s.get("order") or (), strict=False) if o]:
        said.append("it looks the same turned by " + ", by ".join(turned))
    return "; ".join(said)


__all__ = ["PANELS", "ends", "lines", "sheet"]
