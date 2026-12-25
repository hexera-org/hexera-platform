# Responsibility: THE PART'S OPENINGS, PICTURED FOR OPUS (Areen, 22 Dec: "does Opus see a picture of the geometry, the
#   openings"): the part from the sides that show every candidate, and cut open through them, each candidate filled in its
#   role's colour under its number - an opening "3", a hole that could be one "H2", the place the fluid got out "X".
# Owns: the colours, which sides are drawn, where the part is cut.
# Boundaries: triangles and marks in mm in, PNG bytes and plain facts out; drawn by engineer/pictures.Canvas. It names no
#   role and judges nothing.
# Collaborates with: engineer/ws_tools/openings.py (the tool), engineer/scene.py (cameras).
from __future__ import annotations

import math
from typing import Any

import numpy as np

from meshpipeline.engineer.pictures import Canvas, png
from meshpipeline.engineer.scene import NAMED_VIEWS, named_camera, view_basis

COLOURS = {"inlet": (45, 120, 255), "outlet": (255, 130, 20), "not_an_opening": (125, 125, 125),
           "hole": (240, 205, 0), "leak": (230, 20, 40)}
BODY, INSIDE_METAL, EDGE = (196, 206, 220), (96, 74, 62), (70, 80, 95)
SIZE = (900, 680)
#: sides drawn at most (the first is always the three-quarter view)
SIDES = 3
#: a mark is on a cut when its centre is this near it, of its own radius
ON_CUT = 0.35
#: how much a cut through a mark is worth: the openings decide it, the holes break a tie
WORTH = {"inlet": 1.0, "outlet": 1.0, "leak": 1.0, "hole": 0.02, "not_an_opening": 0.01}
#: how thick a mouth is drawn in a cut, of the part's size
CUT_THICK = 0.006


def _unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    return v / (float(np.linalg.norm(v)) or 1.0)


def _patch(mark: dict[str, Any], diag: float, thick: float = 0.002) -> np.ndarray:
    """The mark's own mouth as a thin plate (its measured edge, else a disc of its size), just off the face on both
    sides; thicker in a cut (`thick`, of the part's size), where a mouth is seen from its edge."""
    c, n = np.asarray(mark["at_mm"], float), _unit(mark.get("normal") or [0, 0, 1])
    if mark.get("loop_mm") is not None and len(mark["loop_mm"]) >= 3:
        ring = np.asarray(mark["loop_mm"], float)
    else:
        u = _unit(np.cross(n, [1.0, 0, 0] if abs(n[0]) < 0.9 else [0, 1.0, 0]))
        v, r = np.cross(n, u), _radius(mark, diag)
        a = np.linspace(0, 2 * math.pi, 40, endpoint=False)
        ring = c + r * (np.cos(a)[:, None] * u + np.sin(a)[:, None] * v)
    fan = np.stack([np.broadcast_to(ring.mean(axis=0), ring.shape), ring, np.roll(ring, -1, axis=0)], axis=1)
    off = thick * diag * n
    a, b = ring, np.roll(ring, -1, axis=0)
    return np.concatenate([fan + off, fan - off, np.stack([a - off, b - off, b + off], axis=1),
                           np.stack([a - off, b + off, a + off], axis=1)])


def _radius(mark: dict[str, Any], diag: float) -> float:
    d = float(mark.get("diameter_mm") or max(float(mark.get("width_mm") or 0), float(mark.get("height_mm") or 0)) or 0)
    return max(0.5 * d, 0.008 * diag)


def clip(T: np.ndarray, at: np.ndarray, n: np.ndarray) -> np.ndarray:
    """The part of the triangles behind the plane (the side `n` points away from), cut exactly."""
    s = (T - at) @ n
    keep = s <= 0
    k = keep.sum(axis=1)
    out = [T[k == 3]]
    for want in (1, 2):
        i = np.nonzero(k == want)[0]
        if not len(i):
            continue
        # the odd corner first, the winding kept
        odd = np.argmax(keep[i] if want == 1 else ~keep[i], axis=1)
        t = np.stack([T[i, (odd + j) % 3] for j in range(3)], axis=1)
        d = np.stack([s[i, (odd + j) % 3] for j in range(3)], axis=1)
        p = t[:, 0] + (t[:, 1] - t[:, 0]) * (d[:, 0] / (d[:, 0] - d[:, 1]))[:, None]
        q = t[:, 0] + (t[:, 2] - t[:, 0]) * (d[:, 0] / (d[:, 0] - d[:, 2]))[:, None]
        out += [np.stack([t[:, 0], p, q], axis=1)] if want == 1 else \
            [np.stack([p, t[:, 1], t[:, 2]], axis=1), np.stack([p, t[:, 2], q], axis=1)]
    return np.concatenate(out)


def best_cut(marks: list[dict[str, Any]], box: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """The plane (a point on it, its normal) that runs through the most marks along their own way in: straight to the
    axes, or - for a passage lying across them - through two marks and one's direction. The middle, with no marks."""
    lo, hi = np.asarray(box[:3], float), np.asarray(box[3:], float)
    diag = float(np.linalg.norm(hi - lo))
    if not any(m["kind"] in WORTH for m in marks):
        k = int(np.argmin(hi - lo))
        return (lo + hi) / 2, np.eye(3)[k]
    C = [np.asarray(m["at_mm"], float) for m in marks]
    N = [_unit(m.get("normal") or [0, 0, 1]) for m in marks]
    R = [_radius(m, diag) for m in marks]
    tries = [(c, np.eye(3)[k]) for c in C for k in range(3)]
    near = sorted(range(len(C)), key=lambda i: -WORTH[marks[i]["kind"]])[:12]
    for i in near:
        for j in near:
            n = np.cross(N[i], C[j] - C[i])
            if i != j and np.linalg.norm(n) > 1e-6 * diag:
                tries.append((C[i], _unit(n)))

    def score(c, n) -> float:
        got = sum(WORTH[m["kind"]] * w for m, p, d, r in zip(marks, C, N, R, strict=True)
                  if abs(float((p - c) @ n)) <= ON_CUT * r and (w := 1.0 - abs(float(d @ n))) > 0.3)
        return got + (0.005 if np.max(np.abs(n)) > 0.999 else 0.0)
    return max(tries, key=lambda t: score(*t))


def _sides(marks, box) -> list[str]:
    left = [_unit(m.get("normal") or [0, 0, 1]) for m in marks]
    out: list[str] = []
    names = ["iso", "iso_back", *[n for n in NAMED_VIEWS if n not in ("iso", "iso_back")]]
    while len(out) < SIDES:
        seen = {n: sum(float(d @ _unit(NAMED_VIEWS[n][0])) > 0.25 for d in left) for n in names if n not in out}
        pick = "iso" if not out else max(seen, key=lambda n: seen[n])
        if out and not seen[pick]:
            break
        out.append(pick)
        left = [d for d in left if float(d @ _unit(NAMED_VIEWS[pick][0])) <= 0.25]
    if len(out) == 1:
        out.append("iso_back")
    return out


def _feature_lines(T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The part's own sharp and open edges, so its shape reads in a plain picture."""
    from meshpipeline.cad.open_ends import _Mesh, skin_faces
    m = _Mesh(skin=skin_faces(T))
    e = np.flatnonzero(m.feature | (m.count != 2))
    return m.verts[m.ea[e]], m.verts[m.eb[e]]


def _draw(T, marks, basis, diag, lines, plane=None) -> tuple[bytes, list[str]]:
    P = [_patch(m, diag) if plane is None else clip(_patch(m, diag, CUT_THICK), *plane) for m in marks]
    A = np.concatenate([T, *P]) if P else T
    cv = Canvas(basis, A.reshape(-1, 3), *SIZE)
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    col = np.where(((n @ basis["forward"]) > 0)[:, None], np.array(INSIDE_METAL, float), np.array(BODY, float))
    cv.triangles(T.reshape(-1, 3), np.arange(3 * len(T)).reshape(-1, 3), col, np.full(len(T), -1))
    for k, (m, p) in enumerate(zip(marks, P, strict=True)):
        cv.triangles(p.reshape(-1, 3), np.arange(3 * len(p)).reshape(-1, 3),
                     np.tile(np.array(COLOURS[m["kind"]], float), (len(p), 1)), np.full(len(p), k))
    if len(lines[0]):
        cv.lines(lines[0], lines[1], np.array(EDGE), tol=0.002 * diag)
    seen = []
    for k, m in enumerate(marks):
        y, x = np.nonzero(cv.id == k)
        if len(x) < 6:
            continue
        i = int(np.argmin((x - x.mean()) ** 2 + (y - y.mean()) ** 2))
        cv.text(m["label"], int(x[i]), int(y[i]), box=(255, 255, 255))
        seen.append(m["label"])
    return png(cv.img), seen


def pictures(tris_mm, marks: list[dict[str, Any]], *, cut: dict[str, Any] | None = None, sides: bool = True
             ) -> tuple[list[bytes], list[dict[str, Any]]]:
    """[(PNG)], [{view, shows}]: the sides that show the marks, then the part cut open. `marks`: {label, kind (COLOURS),
    at_mm, normal, diameter_mm | width_mm, height_mm, loop_mm}. `cut`: {"axis": "x"|"y"|"z", "at_mm"} for another plane."""
    T = np.asarray(tris_mm, float).reshape(-1, 3, 3)
    X = T.reshape(-1, 3)
    box = [*X.min(axis=0), *X.max(axis=0)]
    diag = float(np.linalg.norm(np.subtract(box[3:], box[:3]))) or 1.0
    P0, P1 = _feature_lines(T)
    out: list[bytes] = []
    info: list[dict[str, Any]] = []
    for name in _sides(marks, box) if sides else []:
        img, seen = _draw(T, marks, view_basis(named_camera(name, box), box), diag, (P0, P1))
        out.append(img)
        info.append({"view": name, "shows": seen})
    if cut:
        k = "xyz".index(str(cut.get("axis") or "x"))
        at = (np.asarray(box[:3]) + np.asarray(box[3:])) / 2
        if cut.get("at_mm") is not None:
            at[k] = float(cut["at_mm"])
        n = np.eye(3)[k]
    else:
        at, n = best_cut(marks, box)
    # (looked at from the side with more of the part in front of the plane taken away: the deeper half stays)
    if float(((X - at) @ n > 0).mean()) > 0.5:
        n = -n
    up = [0, 0, 1] if abs(n[2]) < 0.9 else [0, 1, 0]
    basis = view_basis({"eye": list(at + 2 * diag * n), "target": list(at), "up": up}, box)
    behind = ((P0 - at) @ n <= 1e-9) & ((P1 - at) @ n <= 1e-9)
    kept = [m for m in marks if float((np.asarray(m["at_mm"], float) - at) @ n) <= _radius(m, diag)]
    img, seen = _draw(clip(T, at, n), kept, basis, diag, (P0[behind], P1[behind]), plane=(at, n))
    out.append(img)
    info.append({"view": "cut open", "through_mm": [round(float(v), 3) for v in at],
                 "normal": [round(float(v), 3) for v in n], "shows": seen})
    return out, info


__all__ = ["COLOURS", "best_cut", "clip", "pictures"]
