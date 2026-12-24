# Responsibility: Pictures for the engineer and the checker: the part or its mesh from the user's camera (or a named view), with numbered labels on parts, faces and edges, chosen places highlighted, and the mesh coloured by element size.
# Boundaries: a small z-buffer renderer in numpy that writes PNG bytes, so it runs anywhere the mesher runs (no display,
#             no GPU). It draws what it is given; the model reads the labels and says "edge 7".
# Collaborates with: engineer/scene.py (geometry, camera), engineer/mesh_facts.py (the mesh), engineer/tools.py.
from __future__ import annotations

import base64
import struct
import zlib
from typing import Any

import numpy as np

from meshpipeline.engineer import bodies as BODIES

# 5 x 7 bitmap glyphs: each row's 5 bits, top row first
_GLYPHS = {
    "H": [17, 17, 17, 31, 17, 17, 17], "X": [17, 17, 10, 4, 10, 17, 17],
    "0": [14, 17, 19, 21, 25, 17, 14], "1": [4, 12, 4, 4, 4, 4, 14], "2": [14, 17, 1, 2, 4, 8, 31],
    "3": [30, 1, 1, 14, 1, 1, 30], "4": [2, 6, 10, 18, 31, 2, 2], "5": [31, 16, 30, 1, 1, 17, 14],
    "6": [6, 8, 16, 30, 17, 17, 14], "7": [31, 1, 2, 4, 8, 8, 8], "8": [14, 17, 17, 14, 17, 17, 14],
    "9": [14, 17, 17, 15, 1, 2, 12], "P": [30, 17, 17, 30, 16, 16, 16], "F": [31, 16, 16, 30, 16, 16, 16],
    "A": [14, 17, 17, 31, 17, 17, 17], "C": [14, 17, 16, 16, 16, 17, 14], "D": [30, 17, 17, 17, 17, 17, 30],
    "I": [14, 4, 4, 4, 4, 4, 14], "L": [16, 16, 16, 16, 16, 16, 31], "M": [17, 27, 21, 21, 17, 17, 17],
    "N": [17, 25, 21, 21, 19, 17, 17], "O": [14, 17, 17, 17, 17, 17, 14], "R": [30, 17, 17, 30, 20, 18, 17],
    "T": [31, 4, 4, 4, 4, 4, 4], "U": [17, 17, 17, 17, 17, 17, 14], "Y": [17, 17, 10, 4, 4, 4, 4],
    "Z": [31, 1, 2, 4, 8, 16, 31], "+": [0, 4, 4, 31, 4, 4, 0],
    "E": [31, 16, 16, 30, 16, 16, 31], "m": [0, 0, 26, 21, 21, 21, 21], " ": [0] * 7, ".": [0, 0, 0, 0, 0, 12, 12], "-": [0, 0, 0, 31, 0, 0, 0],
}
BG = np.array([250, 250, 248], np.uint8)
SOLID = np.array([200, 202, 198], float)
HIGHLIGHT = np.array([214, 96, 77], float)
LINE = np.array([70, 72, 74], np.uint8)
EDGE_HIGHLIGHT = np.array([190, 40, 30], np.uint8)
#: WHOLE-PART PICTURES OF A FINE MESH (the propeller record, 16 Dec: b1-b3 and L3 were solid grey - every element's
#: edges drawn at one or two pixels hid the size colours and the highlighted faces): an element edge shorter than
#: EDGE_MIN_PX on screen is not drawn (its colour carries the size), one of EDGE_FULL_PX or more is drawn in full, and
#: between them it fades in
EDGE_MIN_PX = 3.0
EDGE_FULL_PX = 8.0
#: a highlighted face this small on screen (pixels) gets a ring round it besides its outline, so it shows at any zoom
SMALL_PX = 400
#: triangles up to this many pixels across are drawn in one vectorised pass (a whole part's fine mesh at once)
MID_PX = 8


def png(img: np.ndarray) -> bytes:
    h, w, _ = img.shape
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def data_url(png_bytes: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")


def _size_colour(h: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Fine = deep blue, coarse = yellow, on a log scale between lo and hi."""
    t = np.clip((np.log(np.maximum(h, 1e-12)) - np.log(lo)) / max(np.log(hi) - np.log(lo), 1e-9), 0, 1)
    stops = np.array([[38, 70, 160], [40, 150, 170], [120, 190, 110], [235, 210, 70]], float)
    x = t * (len(stops) - 1)
    i = np.minimum(x.astype(int), len(stops) - 2)
    f = (x - i)[:, None]
    return stops[i] * (1 - f) + stops[i + 1] * f


class Canvas:
    def __init__(self, basis: dict[str, Any], points: np.ndarray, width: int = 960, height: int = 720):
        self.b = basis
        self.w, self.h = width, height
        P = self._plane(points) if len(points) else np.zeros((1, 2))
        lo, hi = P.min(axis=0), P.max(axis=0)
        span = np.maximum(hi - lo, 1e-9)
        self.scale = 0.88 * min(width / span[0], height / span[1])
        self.mid = (lo + hi) / 2
        self.img = np.tile(BG, (height, width, 1))
        self.z = np.full((height, width), np.inf)
        self.id = np.full((height, width), -1, dtype=np.int64)
        #: what lies nearer to the eye than this is cut away
        self.near = -np.inf

    def _plane(self, p: np.ndarray) -> np.ndarray:
        rel = p - self.b["target"]
        return np.stack([rel @ self.b["right"], rel @ self.b["up"]], axis=1)

    def project(self, p: np.ndarray) -> np.ndarray:
        """Pixels (x right, y down) and depth."""
        q = self._plane(p)
        x = (q[:, 0] - self.mid[0]) * self.scale + self.w / 2
        y = self.h / 2 - (q[:, 1] - self.mid[1]) * self.scale
        d = (p - self.b["eye"]) @ self.b["forward"]
        return np.stack([x, y, d], axis=1)

    def triangles(self, X: np.ndarray, T: np.ndarray, colours: np.ndarray, ids: np.ndarray) -> None:
        if not len(T):
            return
        S = self.project(X)
        A, B, C = S[T[:, 0]], S[T[:, 1]], S[T[:, 2]]
        n = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
        nn = np.linalg.norm(n, axis=1)
        light = 0.45 + 0.55 * np.abs((n / np.where(nn > 0, nn, 1)[:, None]) @ self.b["forward"])
        shade = np.clip(colours * light[:, None], 0, 255).astype(np.uint8)
        xmin = np.floor(np.minimum(np.minimum(A[:, 0], B[:, 0]), C[:, 0])).astype(int)
        xmax = np.ceil(np.maximum(np.maximum(A[:, 0], B[:, 0]), C[:, 0])).astype(int)
        ymin = np.floor(np.minimum(np.minimum(A[:, 1], B[:, 1]), C[:, 1])).astype(int)
        ymax = np.ceil(np.maximum(np.maximum(A[:, 1], B[:, 1]), C[:, 1])).astype(int)
        small = (xmax - xmin) * (ymax - ymin) <= 4
        # tiny triangles: their centre and corners as pixels (no holes between them)
        idx = np.nonzero(small)[0]
        if len(idx):
            pts = [(A[idx] + B[idx] + C[idx]) / 3, A[idx], B[idx], C[idx]]
            P = np.concatenate(pts)
            self._splat(P[:, 0].astype(np.int64), P[:, 1].astype(np.int64), P[:, 2],
                        np.tile(idx, len(pts)), shade, ids)
        # triangles up to MID_PX across (the tiny ones too: their splat alone leaves gaps): every pixel centre of
        # their box tested at once, in chunks
        mid = np.nonzero((xmax - xmin <= MID_PX) & (ymax - ymin <= MID_PX))[0]
        off = np.arange(MID_PX + 1)
        ox, oy = (v.ravel() for v in np.meshgrid(off, off, indexing="ij"))
        for c0 in range(0, len(mid), 40000):
            j = mid[c0:c0 + 40000]
            gx = xmin[j][:, None] + ox[None, :]
            gy = ymin[j][:, None] + oy[None, :]
            a, b, c = A[j], B[j], C[j]
            den = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
            ok = np.abs(den) > 1e-12
            den = np.where(ok, den, 1.0)[:, None]
            px, py = gx + 0.5, gy + 0.5
            l1 = ((b[:, 1] - c[:, 1])[:, None] * (px - c[:, 0][:, None])
                  + (c[:, 0] - b[:, 0])[:, None] * (py - c[:, 1][:, None])) / den
            l2 = ((c[:, 1] - a[:, 1])[:, None] * (px - c[:, 0][:, None])
                  + (a[:, 0] - c[:, 0])[:, None] * (py - c[:, 1][:, None])) / den
            l3 = 1 - l1 - l2
            hit = ok[:, None] & (l1 >= -1e-6) & (l2 >= -1e-6) & (l3 >= -1e-6) & (gx <= xmax[j][:, None]) \
                & (gy <= ymax[j][:, None])
            z = l1 * a[:, 2][:, None] + l2 * b[:, 2][:, None] + l3 * c[:, 2][:, None]
            r, k = np.nonzero(hit)
            self._splat(gx[r, k], gy[r, k], z[r, k], j[r], shade, ids)
        for i in np.nonzero(~small & ~((xmax - xmin <= MID_PX) & (ymax - ymin <= MID_PX)))[0]:
            x0, x1 = max(xmin[i], 0), min(xmax[i], self.w - 1)
            y0, y1 = max(ymin[i], 0), min(ymax[i], self.h - 1)
            if x0 > x1 or y0 > y1:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            a, b, c = A[i], B[i], C[i]
            den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(den) < 1e-12:
                continue
            l1 = ((b[1] - c[1]) * (gx - c[0]) + (c[0] - b[0]) * (gy - c[1])) / den
            l2 = ((c[1] - a[1]) * (gx - c[0]) + (a[0] - c[0]) * (gy - c[1])) / den
            l3 = 1 - l1 - l2
            inside = (l1 >= -1e-6) & (l2 >= -1e-6) & (l3 >= -1e-6)
            if not inside.any():
                continue
            z = l1 * a[2] + l2 * b[2] + l3 * c[2]
            zb = self.z[y0:y1 + 1, x0:x1 + 1]
            win = inside & (z < zb) & (z >= self.near)
            zb[win] = z[win]
            self.img[y0:y1 + 1, x0:x1 + 1][win] = shade[i]
            self.id[y0:y1 + 1, x0:x1 + 1][win] = ids[i]

    def _splat(self, x: np.ndarray, y: np.ndarray, z: np.ndarray, tri: np.ndarray, shade: np.ndarray,
               ids: np.ndarray) -> None:
        """Pixels (x, y) at depths z of triangles `tri`: the nearest at each pixel kept where it is nearer than what
        is there."""
        inside = (x >= 0) & (x < self.w) & (y >= 0) & (y < self.h) & (z >= self.near)
        x, y, z, tri = x[inside], y[inside], z[inside], tri[inside]
        if not len(x):
            return
        pix = y * self.w + x
        o = np.lexsort((z, pix))
        sel = o[np.r_[True, pix[o][1:] != pix[o][:-1]]]
        zf, imf, idf = self.z.reshape(-1), self.img.reshape(-1, 3), self.id.reshape(-1)
        sel = sel[z[sel] < zf[pix[sel]]]
        zf[pix[sel]] = z[sel]
        imf[pix[sel]] = shade[tri[sel]]
        idf[pix[sel]] = ids[tri[sel]]

    def lines(self, P0: np.ndarray, P1: np.ndarray, colour: np.ndarray, width: int = 1, tol: float = 0.0,
              alpha: np.ndarray | None = None) -> None:
        """Segments drawn where they are not hidden behind a surface (tol: how far in front they may sit); alpha, one
        per segment, blends a segment into what is under it (1 = drawn in full)."""
        if not len(P0):
            return
        a, b = self.project(P0), self.project(P1)
        # (only the piece of each in the picture is walked along: a long one is drawn as closely there as a short one)
        t0, t1 = _in_frame(a, b, self.w, self.h)
        on = t0 < t1
        a, b = a[on] + (b[on] - a[on]) * t0[on, None], a[on] + (b[on] - a[on]) * t1[on, None]
        alpha = None if alpha is None else np.asarray(alpha, float)[on]
        if not len(a):
            return
        length = np.ceil(np.maximum(np.abs(b[:, 0] - a[:, 0]), np.abs(b[:, 1] - a[:, 1]))).astype(int) + 2
        length = np.clip(length, 2, 2000)
        seg = np.repeat(np.arange(len(a)), length)
        t = np.concatenate([np.linspace(0, 1, n) for n in length]) if len(length) < 4000 else \
            (np.arange(len(seg)) - np.repeat(np.cumsum(length) - length, length)) / np.repeat(length - 1, length)
        p = a[seg] + (b[seg] - a[seg]) * t[:, None]
        mix = None if alpha is None else np.clip(np.asarray(alpha, float)[seg], 0.0, 1.0)[:, None]
        for dx in range(width):
            for dy in range(width):
                x = np.clip((p[:, 0] + dx - width // 2).astype(int), 0, self.w - 1)
                y = np.clip((p[:, 1] + dy - width // 2).astype(int), 0, self.h - 1)
                ok = (p[:, 2] <= self.z[y, x] + tol) & (p[:, 2] >= self.near)
                if mix is None:
                    self.img[y[ok], x[ok]] = colour
                else:
                    under = self.img[y[ok], x[ok]].astype(float)
                    self.img[y[ok], x[ok]] = (under * (1.0 - mix[ok]) + np.asarray(colour, float) * mix[ok]
                                              ).astype(np.uint8)

    def text(self, label: str, x: int, y: int, colour=(20, 20, 20), box=(255, 255, 255), scale: int = 2) -> None:
        # never under the scale strip's corner: a label that would sit there is lifted just above it
        x0, y0, x1, _y1 = strip_box(self.h, self.w)
        half_w, half_h = (6 * len(label) + 1) * scale // 2, 9 * scale // 2
        if x - half_w < x1 and x + half_w > x0 and y + half_h > y0:
            y = y0 - half_h - 2
        _text(self.img, label, x, y, colour, box, scale)


def _in_frame(a: np.ndarray, b: np.ndarray, w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    """From where to where (0 to 1) each segment lies in the picture; the first is not under the second where none of it does."""
    t0, t1 = np.zeros(len(a)), np.ones(len(a))
    for k, most in ((0, w), (1, h)):
        d = b[:, k] - a[:, k]
        flat = d == 0
        with np.errstate(divide="ignore", invalid="ignore"):
            u, v = (0.0 - a[:, k]) / d, (most - a[:, k]) / d
        inside = (a[:, k] >= 0) & (a[:, k] <= most)
        t0 = np.maximum(t0, np.where(flat, np.where(inside, 0.0, 2.0), np.minimum(u, v)))
        t1 = np.minimum(t1, np.where(flat, 1.0, np.maximum(u, v)))
    return t0, t1


def _text(img: np.ndarray, label: str, x: int, y: int, colour=(20, 20, 20), box=(255, 255, 255),
          scale: int = 2) -> None:
    H, W = img.shape[:2]
    w = (6 * len(label) + 1) * scale
    h = 9 * scale
    x0 = int(np.clip(x - w // 2, 0, W - w - 1))
    y0 = int(np.clip(y - h // 2, 0, H - h - 1))
    img[y0:y0 + h, x0:x0 + w] = box
    img[y0, x0:x0 + w] = (90, 90, 90)
    img[y0 + h - 1, x0:x0 + w] = (90, 90, 90)
    for k, ch in enumerate(label):
        rows = _GLYPHS.get(ch, _GLYPHS[" "])
        for r, bits in enumerate(rows):
            for col in range(5):
                if bits >> (4 - col) & 1:
                    yy = y0 + (r + 1) * scale
                    xx = x0 + (1 + 6 * k + col) * scale
                    img[yy:yy + scale, xx:xx + scale] = colour


def _inside(T: np.ndarray, of: np.ndarray | None) -> np.ndarray:
    """Which sides of the triangles (n, 3) lie inside their own element (`of`, one per triangle; None: each is one), as a
    quadrilateral's diagonal does: the element has them twice, with another corner across."""
    if of is None or len(np.unique(of)) == len(T):
        return np.zeros(T.shape, bool)
    a, b, across, el = T.ravel(), np.roll(T, -1, axis=1).ravel(), np.roll(T, -2, axis=1).ravel(), np.repeat(of, 3)
    side = np.minimum(a, b) * (int(T.max()) + 1) + np.maximum(a, b)
    order = np.lexsort((across, el, side))
    side, el, across = side[order], el[order], across[order]
    first = np.r_[0, np.flatnonzero((side[1:] != side[:-1]) | (el[1:] != el[:-1])) + 1]
    last = np.r_[first[1:], len(side)] - 1
    out = np.empty(len(side), bool)
    out[order] = np.repeat(across[first] != across[last], last - first + 1)
    return out.reshape(-1, 3)


def _element_sizes(X: np.ndarray, T: np.ndarray, of: np.ndarray | None, inside: np.ndarray) -> np.ndarray:
    """The mean side of the element each triangle is of, mm: its own sides, none that lies inside it."""
    side = np.linalg.norm(X[T] - X[np.roll(T, -1, axis=1)], axis=2)
    if of is None or not inside.any():
        return side.mean(axis=1)
    k = np.unique(of, return_inverse=True)[1].reshape(-1)
    return (np.bincount(k, (side * ~inside).sum(axis=1)) / np.maximum(np.bincount(k, (~inside).sum(axis=1)), 1))[k]


def _mesh_edges(cv: Canvas, X: np.ndarray, T: np.ndarray, tol: float, inside: np.ndarray) -> float:
    """The elements' edges, each drawn as long as it shows on screen (EDGE_MIN_PX..EDGE_FULL_PX fades it in), none that
    lies `inside` one; the share of edges drawn."""
    if not len(T):
        return 0.0
    e = np.unique(np.sort(np.stack([T, np.roll(T, -1, axis=1)], axis=2)[~inside], axis=1), axis=0)
    S = cv.project(X)
    px = np.hypot(S[e[:, 0], 0] - S[e[:, 1], 0], S[e[:, 0], 1] - S[e[:, 1], 1])
    a = np.clip((px - EDGE_MIN_PX) / (EDGE_FULL_PX - EDGE_MIN_PX), 0.0, 1.0)
    keep = a > 0
    if keep.any():
        full = bool((a[keep] >= 1.0).all())
        cv.lines(X[e[keep, 0]], X[e[keep, 1]], LINE, 1, tol, alpha=None if full else a[keep])
    return float(keep.mean())


def _grow(mask: np.ndarray, n: int) -> np.ndarray:
    m = mask.copy()
    for _ in range(n):
        g = m.copy()
        g[1:] |= m[:-1]
        g[:-1] |= m[1:]
        g[:, 1:] |= m[:, :-1]
        g[:, :-1] |= m[:, 1:]
        m = g
    return m


def _outline(cv: Canvas, ids: set[int]) -> bool:
    """A highlighted face's visible pixels outlined in red, with a ring round it when it is small on screen: it shows
    at any zoom. False when no pixel of it is seen from this view."""
    mask = np.isin(cv.id, list(ids))
    if not mask.any():
        return False
    cv.img[_grow(mask, 2) & ~mask] = EDGE_HIGHLIGHT
    n = int(mask.sum())
    if n < SMALL_PX:
        ys, xs = np.nonzero(mask)
        cx, cy, r = float(xs.mean()), float(ys.mean()), max(16.0, 2.0 * float(np.sqrt(n)))
        t = np.linspace(0.0, 2.0 * np.pi, 720)
        for dr in (0.0, 1.0, 2.0):
            x = np.clip((cx + (r + dr) * np.cos(t)).astype(int), 0, cv.w - 1)
            y = np.clip((cy + (r + dr) * np.sin(t)).astype(int), 0, cv.h - 1)
            cv.img[y, x] = EDGE_HIGHLIGHT
    return True


MARK = np.array([220, 30, 30], np.uint8)
#: the offending element(s) outlined in a close-up: the first (the bad one, or the smaller of a jump) magenta, the
#: next (its neighbour across the jump) orange
ELEMENT_OUTLINE = (np.array([255, 0, 220], np.uint8), np.array([255, 140, 0], np.uint8))
#: an element's edges by its corner count (tetrahedron, pyramid, prism, hexahedron)
ELEMENT_EDGES = {
    4: [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)],
    5: [(0, 1), (1, 2), (2, 3), (3, 0), (0, 4), (1, 4), (2, 4), (3, 4)],
    6: [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)],
    8: [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)],
}
#: the scale strip in a picture's corner: its size on the full image (it is halved on the sheet)
STRIP_W, STRIP_H, STRIP_TEXT = 300, 16, 3


def strip_box(h: int, w: int) -> tuple[int, int, int, int]:
    """The scale strip's corner of a picture (left, top, right, bottom, with its labels and a margin): no label is
    put there."""
    top = h - STRIP_H - 12 - 9 * STRIP_TEXT - 6
    return 0, top - 6, 12 + STRIP_W + 6, h


def scale_strip(img: np.ndarray, lo: float, hi: float) -> None:
    """A thin colour strip in the picture's lower left corner with its two end sizes written at its ends, so a
    picture reads on its own: every picture has its own scale (Areen, 16 Dec: blue in one tile was 0.11 mm and in
    another 0.23 mm)."""
    h, w = img.shape[:2]
    left, top = 12, h - STRIP_H - 12 - 9 * STRIP_TEXT - 6
    if top < 0 or left + STRIP_W >= w:
        return
    t = np.exp(np.linspace(np.log(lo), np.log(max(hi, lo * 1.0001)), STRIP_W))
    row = _size_colour(t, lo, max(hi, lo * 1.0001)).astype(np.uint8)
    img[top - 2:top + STRIP_H + 2, left - 2:left + STRIP_W + 2] = (40, 40, 40)
    img[top:top + STRIP_H, left:left + STRIP_W] = row[None, :, :]
    a, b = f"{lo:.3g} mm", f"{hi:.3g} mm"
    y = top + STRIP_H + 4 + 9 * STRIP_TEXT // 2
    wa, wb = (6 * len(a) + 1) * STRIP_TEXT, (6 * len(b) + 1) * STRIP_TEXT
    # _text centres its label on (x, y): the fine end's size under the strip's left end, the coarse end's under its
    # right end
    _text(img, a, left + wa // 2, y, scale=STRIP_TEXT)
    _text(img, b, max(left + wa + wb // 2 + 6, left + STRIP_W - wb // 2), y, scale=STRIP_TEXT)


def _outline_elements(cv: Canvas, X: np.ndarray, Ts: np.ndarray, elements: list[dict[str, Any]], tol: float
                      ) -> list[str]:
    """Each offending element outlined where it shows: the drawn mesh triangles within about its own size of its
    centre (a few at most), in ELEMENT_OUTLINE's colour for its place in the list. Says which showed."""
    cent = X[Ts].mean(axis=1)
    said: list[str] = []
    # the first element (the bad one) is drawn last, over its neighbours
    for k, el in reversed(list(enumerate(elements[:6]))):
        p = np.asarray(el.get("at_mm") or [0, 0, 0], float)
        size = max(float(el.get("size_mm") or 0.0), 1e-9)
        colour = ELEMENT_OUTLINE[min(k, len(ELEMENT_OUTLINE) - 1)]
        name = "magenta" if k == 0 else "orange"
        corners = el.get("corners_mm")
        if corners and len(corners) in ELEMENT_EDGES:
            # the element itself: its edges drawn over everything, so it shows even under the surface
            Q = np.asarray(corners, float)
            ed = np.asarray(ELEMENT_EDGES[len(corners)])
            cv.lines(Q[ed[:, 0]], Q[ed[:, 1]], np.array([20, 20, 20], np.uint8), 5, np.inf)
            cv.lines(Q[ed[:, 0]], Q[ed[:, 1]], colour, 3, np.inf)
            s = cv.project(Q)
            span = float(np.ptp(s[:, :2], axis=0).max())
            if span < 24.0:
                # small on screen: a ring round it too, so it is seen at a glance
                cx, cy = s[:, 0].mean(), s[:, 1].mean()
                r = max(14.0, span)
                t = np.linspace(0.0, 2.0 * np.pi, 360)
                for dr in (0.0, 1.0, 2.0):
                    x = np.clip((cx + (r + dr) * np.cos(t)).astype(int), 0, cv.w - 1)
                    y = np.clip((cy + (r + dr) * np.sin(t)).astype(int), 0, cv.h - 1)
                    cv.img[y, x] = colour
            said.insert(0, f"the {size:.3g} mm element drawn in {name} (its edges, over the surface"
                        + (", ringed" if span < 24.0 else "") + ")")
            continue
        d = np.linalg.norm(cent - p, axis=1)
        pick = np.flatnonzero(d <= 0.8 * size)
        pick = pick[np.argsort(d[pick])][:4]
        if not len(pick):
            said.insert(0, f"the {name} element ({size:.3g} mm) is inside the part: the cross marks the surface over it")
            continue
        tri = Ts[pick]
        P0 = np.vstack([X[tri[:, 0]], X[tri[:, 1]], X[tri[:, 2]]])
        P1 = np.vstack([X[tri[:, 1]], X[tri[:, 2]], X[tri[:, 0]]])
        cv.lines(P0, P1, colour, 3, tol)
        said.insert(0, f"the {size:.3g} mm element outlined in {name}")
    return said


def nearest_triangles(X: np.ndarray, T: np.ndarray, p: np.ndarray, most: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """(the triangles nearest one place, nearest first; how far each is), however long they are: one pass over a whole mesh."""
    from meshpipeline.cad.nearest_triangle import _from
    C = X[T]
    box = np.linalg.norm(np.maximum(0.0, np.maximum(C.min(axis=1) - p, p - C.max(axis=1))), axis=1)
    order = np.argsort(box, kind="stable")
    near, d = order[:0], np.zeros(0)
    for k in range(0, len(order), 512):                    # (a triangle is no nearer than its box)
        if len(d) >= most and box[order[k]] >= d[most - 1]:
            break
        at = order[k:k + 512]
        near, d = np.concatenate([near, at]), np.concatenate([d, _from(p, C[at])])
        keep = np.argsort(d, kind="stable")[:most]
        near, d = near[keep], d[keep]
    return near, d


def _in_front(X: np.ndarray, T: np.ndarray, p: np.ndarray, way: np.ndarray, off: float) -> float:
    """How far the first triangle is from one place, going this way (inf: none is there); one nearer than `off` is the
    surface the place lies on."""
    a = np.cross(way, [1.0, 0.0, 0.0] if abs(way[0]) < 0.9 else [0.0, 1.0, 0.0])
    a /= np.linalg.norm(a)
    q = (X - p) @ np.stack([a, np.cross(way, a), way], axis=1)
    A, B, C = q[T[:, 0]], q[T[:, 1]], q[T[:, 2]]
    u, v, w = (P[:, 0] * Q[:, 1] - P[:, 1] * Q[:, 0] for P, Q in ((B, C), (C, A), (A, B)))
    s = u + v + w
    hit = (((u >= 0) & (v >= 0) & (w >= 0)) | ((u <= 0) & (v <= 0) & (w <= 0))) & (s != 0)
    t = (u[hit] * A[hit, 2] + v[hit] * B[hit, 2] + w[hit] * C[hit, 2]) / s[hit]
    return float(t[t > off].min(initial=np.inf))


def closeup(scene, mesh, at: list[float], *, radius_mm: float, label: list[str] | None = None,
            width: int = 720, height: int = 540, highlight: list[str] | None = None,
            mark: bool = True, elements: list[dict[str, Any]] | None = None,
            lines: tuple[np.ndarray, str] | None = None) -> tuple[bytes, dict[str, Any]]:
    """A close-up of the mesh round one spot (a bad element's centre), radius_mm above and below it: EVERY element that
    reaches into the picture, cut off at its edge, coloured by size with its edges drawn, seen from the side the spot lies
    on, the spot marked with a red cross and the named faces and edges labelled. What stands in front of the spot is cut
    away and said. `lines`: segments (n, 2, 3) drawn in magenta, and what they are."""
    img, info = closeup_image(scene, mesh, at, radius_mm=radius_mm, label=label, width=width, height=height,
                              highlight=highlight, mark=mark, elements=elements, lines=lines)
    return png(img), info


def closeup_image(scene, mesh, at: list[float], *, radius_mm: float, label: list[str] | None = None,
                  width: int = 720, height: int = 540, highlight: list[str] | None = None,
                  mark: bool = True, elements: list[dict[str, Any]] | None = None,
                  lines: tuple[np.ndarray, str] | None = None) -> tuple[np.ndarray, dict[str, Any]]:
    """closeup's picture as an image array (highlighted faces outlined; the red cross only when mark; the offending
    `elements` - [{at_mm, size_mm}] - outlined)."""
    cv, info = _closeup_canvas(scene, mesh, at, radius_mm=radius_mm, label=label, width=width, height=height,
                               mark=mark, highlight=highlight, elements=elements, lines=lines)
    if cv is None:
        return np.tile(BG, (height, width, 1)), info
    return cv.img, info


#: the eye of a close-up stands this many of its radii off. What lies more than one radius behind the spot pales, over the
#: next three, to this share of the background
EYE, PALE = 6.0, 0.7


def _closeup_canvas(scene, mesh, at: list[float], *, radius_mm: float, label: list[str] | None = None,
                    width: int = 720, height: int = 540, mark: bool = True,
                    highlight: list[str] | None = None,
                    elements: list[dict[str, Any]] | None = None,
                    lines: tuple[np.ndarray, str] | None = None) -> tuple[Canvas | None, dict[str, Any]]:
    from meshpipeline.engineer.scene import view_basis
    X, T, owner = mesh.MX, mesh.MT, mesh.MF
    p = np.asarray(at, float)
    info: dict[str, Any] = {"at_mm": [round(float(v), 4) for v in p]}
    if not len(T):
        return None, {**info, "note": "no surface mesh to show"}
    diag, r = float(scene.diag), max(float(radius_mm), 1e-6)
    near, dist = nearest_triangles(X, T, p)
    off = float(dist[0])
    if off > r:                                            # (nothing would be in the picture: as wide as the surface is away)
        r = 1.5 * off
    info["radius_mm"] = round(r, 4)
    # seen from the side the spot lies on; on the surface itself from outside the part, or from inside where that is free
    A, B, C = X[T[near[0]]]
    normal = np.cross(B - A, C - A)
    normal = normal / (np.linalg.norm(normal) or 1.0)
    away, middle = float(normal @ (p - A)), (np.asarray(scene.box[:3], float) + np.asarray(scene.box[3:], float)) / 2
    lies_off = off > 1e-3 * r and abs(away) > 0.5 * off
    if away < 0 if lies_off else float(normal @ ((A + B + C) / 3 - middle)) < 0:
        normal = -normal
    ways = [w / (np.linalg.norm(w) or 1.0) for w in (side * normal + np.array([0.35, -0.35, 0.3]) * 0.5 for side in ((1,) if lies_off else (1, -1)))]
    free = [_in_front(X, T, p, w, 1e-6 * diag + 1e-3 * r) for w in ways]
    n = 0 if free[0] == np.inf else int(np.argmax(free))
    view, front = ways[n], free[n]
    eye = p + view * r * EYE
    basis = view_basis({"eye": list(eye), "target": list(p), "up": [0, 0, 1] if abs(view[2]) < 0.9 else [0, 1, 0]},
                       scene.box)
    cv = Canvas(basis, np.array([p + side * r * basis[way] for way in ("right", "up") for side in (-1.0, 1.0)]), width, height)
    high = height / cv.scale
    basis["source"] = f"a close-up {float(f'{high * width / height:.3g}'):g} mm wide and {float(f'{high:.3g}'):g} mm high round the spot"
    if front < np.inf:
        cv.near = EYE * r - 0.5 * front
    # EVERY TRIANGLE WHOSE BOX TOUCHES THE PICTURE (Areen, 22 Dec: long ones were left out by their middles, and Opus took the
    # white they left for a gap in the wall)
    S = cv.project(X)[T]
    low, up = S.min(axis=1), S.max(axis=1)
    sel = np.flatnonzero((up[:, 0] >= 0) & (low[:, 0] <= width) & (up[:, 1] >= 0) & (low[:, 1] <= height) & (up[:, 2] >= cv.near))
    if not len(sel):
        return None, {**info, "note": "no triangle reaches into this view"}
    of = getattr(mesh, "ME", None)
    if of is not None:                                     # (whole elements: of half a quadrilateral the line it is split along is a side)
        sel = np.flatnonzero(np.isin(of, of[sel]))
    Ts, of = T[sel], None if of is None else of[sel]
    inside = _inside(Ts, of)
    edge_len = _element_sizes(X, Ts, of, inside)
    lo, hi = float(edge_len.min()), float(edge_len.max())
    hi = max(hi, lo * 1.01)
    cv.triangles(X, Ts, _size_colour(edge_len, lo, hi), owner[sel])
    tol = r * 0.02
    _mesh_edges(cv, X, Ts, tol, inside)
    pale = np.where(np.isfinite(cv.z), np.clip((cv.z - (EYE + 1.0) * r) / (3.0 * r), 0.0, 1.0), 0.0)[..., None] * PALE
    cv.img = (cv.img * (1.0 - pale) + BG * pale).astype(np.uint8)
    info["drawn"] = ("every element that reaches into it, cut off at its edge; paler is farther behind the spot, white is where nothing is"
                     + (f"; what stands more than {0.5 * front:.3g} mm in front of the spot is cut away" if front < np.inf else ""))
    if lines is not None and len(lines[0]):
        cv.lines(lines[0][:, 0], lines[0][:, 1], ELEMENT_OUTLINE[0], 3, tol)
        info["outlined"] = lines[1]
    hidden = [ref for ref in highlight or [] if ref.startswith("F") and ref[1:].isdigit()
              and not _outline(cv, {int(ref[1:])})]
    if hidden:
        info["highlights_hidden"] = hidden
    shown: list[str] = []
    for ref in label or []:
        if ref.startswith("F") and ref[1:].isdigit():
            got = _anchor(cv, {int(ref[1:])})
            if got:
                cv.text(ref, *got)
                shown.append(ref)
        elif ref.startswith("E") and ref[1:].isdigit():
            pts = scene.L[scene.Lc == int(ref[1:])]
            if len(pts):
                inside = pts[np.linalg.norm(pts - p, axis=1) <= r * 1.5]
                if len(inside) > 1:
                    cv.lines(inside[:-1], inside[1:], EDGE_HIGHLIGHT, 3, tol * 3)
                    s = cv.project(inside[len(inside) // 2:len(inside) // 2 + 1])[0]
                    cv.text(ref, int(np.clip(s[0], 0, cv.w - 1)), int(np.clip(s[1], 0, cv.h - 1)),
                            colour=(150, 20, 20))
                    shown.append(ref)
    if mark:
        s = cv.project(p[None, :])[0]
        x, y = int(round(s[0])), int(round(s[1]))
        for t in range(-9, 10):
            for dx, dy in ((t, t), (t, -t)):
                for w in (-1, 0, 1):
                    xx, yy = x + dx + w, y + dy
                    if 0 <= xx < cv.w and 0 <= yy < cv.h:
                        cv.img[yy, xx] = MARK
        info["mark"] = "the red cross is the spot"
    if elements:
        info["outlined"] = _outline_elements(cv, X, Ts, elements, tol)
    scale_strip(cv.img, lo, hi)
    info.update(view=basis["source"], labels_shown=shown,
                colour_scale=f"deep blue = {lo:.3g} mm elements, yellow = {hi:.3g} mm (log scale); the strip in the "
                             "corner shows it")
    return cv, info


def _anchor(canvas: Canvas, ids: set[int]) -> tuple[int, int] | None:
    mask = np.isin(canvas.id, list(ids))
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    # the visible pixel nearest the middle of the visible patch (so a label sits ON its face)
    mx, my = np.median(xs), np.median(ys)
    k = int(np.argmin((xs - mx) ** 2 + (ys - my) ** 2))
    return int(xs[k]), int(ys[k])


def render(scene, basis: dict[str, Any], *, mesh=None, highlight: list[str] | None = None,
           label: str | list[str] = "parts", width: int = 960, height: int = 720) -> tuple[bytes, dict[str, Any]]:
    """A picture of the part (or of its mesh, coloured by element size) and what it shows, for the model. A mesh's
    edges are drawn only where its elements are big enough on screen to show them (else its colours carry the sizes);
    highlighted faces are outlined (ringed when small) and labelled. The close-ups of a fine mesh are the picture set's
    (engineer/picture_set.py)."""
    img, info = render_image(scene, basis, mesh=mesh, highlight=highlight, label=label, width=width, height=height)
    return png(img), info


def render_image(scene, basis: dict[str, Any], *, mesh=None, highlight: list[str] | None = None,
                 label: str | list[str] = "parts", width: int = 960,
                 height: int = 720) -> tuple[np.ndarray, dict[str, Any]]:
    """render's picture as an image array."""
    highlight = list(highlight or [])
    hl_faces = {int(r[1:]) for r in highlight if r.startswith("F")}
    hl_parts = {r for r in highlight if BODIES.is_part(r)}
    hl_edges = {int(r[1:]) for r in highlight if r.startswith("E")}
    face_part = {int(f["tag"]): f["parts"] for f in scene.facts["faces"]} or \
        {int(f[1:]): [p["id"]] for p in scene.facts["parts"] for f in p.get("faces") or []}         # (bodies before their join)
    for s, parts in face_part.items():
        if hl_parts & set(parts):
            hl_faces.add(s)
    info: dict[str, Any] = {"view": basis["source"], "highlighted": highlight}
    if mesh is not None and len(mesh.MT):
        X, T, owner = mesh.MX, mesh.MT, mesh.MF
        inside = _inside(T, getattr(mesh, "ME", None))
        edge_len = _element_sizes(X, T, getattr(mesh, "ME", None), inside)
        lo, hi = float(np.percentile(edge_len, 1)), float(np.percentile(edge_len, 99))
        hi = max(hi, lo * 1.01)
        colours = _size_colour(edge_len, lo, hi)
        if hl_faces:
            colours[np.isin(owner, list(hl_faces))] = colours[np.isin(owner, list(hl_faces))] * 0.4 + HIGHLIGHT * 0.6
        info["colour_scale"] = f"deep blue = {lo:.3g} mm elements, yellow = {hi:.3g} mm (log scale)"
    else:
        X, T, owner = scene.X, scene.T, scene.F
        colours = np.tile(SOLID, (len(T), 1))
        if hl_faces:
            colours[np.isin(owner, list(hl_faces))] = HIGHLIGHT
    cv = Canvas(basis, X, width, height)
    cv.triangles(X, T, colours, owner)
    tol = basis["diag"] * 2e-3
    if mesh is not None and len(mesh.MT):
        drawn = _mesh_edges(cv, X, T, tol, inside)
        scale_strip(cv.img, lo, hi)
        if drawn < 0.999:
            info["edges"] = (f"element edges drawn where elements are at least {EDGE_MIN_PX:g} pixels across "
                             f"({100.0 * drawn:.0f}% of them); elsewhere the colours show the sizes")
    # the CAD's edges as lines (the shape's outline), highlighted ones thick and red
    L, Lc = scene.L, scene.Lc
    if len(L) > 1:
        same = Lc[:-1] == Lc[1:]
        a, b, c = L[:-1][same], L[1:][same], Lc[:-1][same]
        if mesh is None:
            cv.lines(a, b, LINE, 1, tol)
        if hl_edges:
            m = np.isin(c, list(hl_edges))
            cv.lines(a[m], b[m], EDGE_HIGHLIGHT, 3, tol * 3)
    # highlighted faces outlined (and ringed when small) so they show at any zoom; one not seen from here is said
    seen_hl, hidden_hl = [], []
    for s in sorted(hl_faces):
        (seen_hl if _outline(cv, {s}) else hidden_hl).append(f"F{s}")
    if hl_faces:
        info["highlights_shown"] = seen_hl
        if hidden_hl:
            info["highlights_hidden"] = hidden_hl
            info["highlights_note"] = "not seen from this view: turn the camera to see them"
    shown: list[str] = []
    wanted = [label] if isinstance(label, str) else list(label)
    named_hl = [r for r in highlight if r.startswith("F") and r in seen_hl and r not in wanted]
    wanted = wanted + named_hl
    if "parts" in wanted:
        for p in scene.facts["parts"]:
            ids = {int(f[1:]) for f in p["faces"]}
            at = _anchor(cv, ids)
            if at:
                cv.text(p["id"], *at, colour=(255, 255, 255), box=(40, 40, 40))
                shown.append(p["id"])
    face_ids = ([int(f["tag"]) for f in scene.facts["faces"]] if "faces" in wanted else
                [int(r[1:]) for r in wanted if isinstance(r, str) and r.startswith("F")])
    for s in face_ids:
        at = _anchor(cv, {s})
        if at:
            cv.text(f"F{s}", *at)
            shown.append(f"F{s}")
    edge_ids = ([int(e["tag"]) for e in scene.facts["edges"]] if "edges" in wanted else
                [int(r[1:]) for r in wanted if isinstance(r, str) and r.startswith("E")])
    for c in edge_ids:
        pts = L[Lc == c]
        if not len(pts):
            continue
        S = cv.project(pts)
        for k in (len(S) // 2, len(S) // 3, 2 * len(S) // 3, 1, len(S) - 2):
            k = int(np.clip(k, 0, len(S) - 1))
            x, y = int(np.clip(S[k, 0], 0, cv.w - 1)), int(np.clip(S[k, 1], 0, cv.h - 1))
            if S[k, 2] <= cv.z[y, x] + tol * 3:
                cv.text(f"E{c}", x, y, colour=(150, 20, 20))
                shown.append(f"E{c}")
                break
    info["labels_shown"] = shown
    return cv.img, info


# ------------------------------------------------------------------------------------------------- the section cut
#: a cell's faces by corner count (render/volume_quality's table: tetrahedron, pyramid, wedge, hexahedron)
_CELL_FACES: dict[int, tuple[tuple[int, ...], ...]] = {
    4: ((0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)),
    5: ((0, 3, 2, 1), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)),
    6: ((0, 2, 1), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)),
    8: ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)),
}
AXES = {"x": 0, "y": 1, "z": 2}


def section_faces(points: np.ndarray, cells: list[np.ndarray], axis: int, at: float, *,
                  keep_above: bool = False) -> dict[str, np.ndarray]:
    """THE CUT THE USER SEES IN THE VIEWER (apps/console/public/static/js/viewer/section_volume.js), for any cell kinds: every cell whose centre
    is on the kept side of the plane stays whole; drawn are the faces of kept cells not shared with another kept cell -
    the part's skin, and the plane's own faces made of real element faces (`cut`). Faces come as triangles (a quad as
    two), each with its cell (an index into the cells in block order) and whether it is on the cut."""
    P = np.asarray(points, dtype=np.float64)
    rows, first = [], 0
    sizes = []
    for block in cells:
        B = np.asarray(block, dtype=np.int64)
        if not len(B) or B.shape[1] not in _CELL_FACES:
            continue
        X = P[B]
        c = X.mean(axis=1)[:, axis]
        keep = c > at if keep_above else c <= at
        e = [np.linalg.norm(X[:, i] - X[:, j], axis=1) for i in range(B.shape[1]) for j in range(i + 1, B.shape[1])]
        sizes.append(np.mean(np.stack(e), axis=0))
        for f in _CELL_FACES[B.shape[1]]:
            face = B[:, list(f)]
            pad = np.full((len(B), 4), -1, dtype=np.int64)
            pad[:, :len(f)] = face
            rows.append((pad, keep, first + np.arange(len(B))))
        first += len(B)
    if not rows:
        return {"tris": np.zeros((0, 3), np.int64), "cell": np.zeros(0, np.int64), "cut": np.zeros(0, bool),
                "size": np.zeros(0), "cells": 0, "faces": np.zeros((0, 4), np.int64)}
    F = np.concatenate([r[0] for r in rows])
    K = np.concatenate([r[1] for r in rows])
    O = np.concatenate([r[2] for r in rows])
    key = np.sort(np.where(F < 0, np.iinfo(np.int64).max, F), axis=1)
    _u, inv, count_all = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    kept_count = np.bincount(inv[K], minlength=len(count_all))
    draw = K & (kept_count[inv] == 1)                 # a kept cell's face no other kept cell shares
    cut = draw & (count_all[inv] == 2)                # ... shared with a cell cut away: the plane's own face
    Fd, Od, Cd = F[draw], O[draw], cut[draw]
    tri = Fd[:, [0, 1, 2]]
    quad = Fd[:, 3] >= 0
    tris = np.concatenate([tri, Fd[quad][:, [0, 2, 3]]])
    cell = np.concatenate([Od, Od[quad]])
    on_cut = np.concatenate([Cd, Cd[quad]])
    return {"tris": tris, "cell": cell, "cut": on_cut, "size": np.concatenate(sizes), "cells": int(first), "faces": Fd}


def section(scene, points, cells: list[np.ndarray], *, axis: str = "x", at_mm: float | None = None,
            keep: str = "below", basis: dict[str, Any] | None = None, width: int = 960,
            height: int = 720) -> tuple[bytes, dict[str, Any]]:
    """A picture of the mesh cut by a plane across X, Y or Z, as the user's Section shows it: whole elements on the kept
    side, the faces on the plane drawn with their edges and every face coloured by its element's size - so the elements
    across a wall can be counted. Without a camera it looks at the cut face straight on, a little from the side."""
    k = AXES.get(str(axis).lower(), 0)
    P = np.asarray(points, dtype=np.float64)
    lo_b, hi_b = float(P[:, k].min()), float(P[:, k].max())
    at = (lo_b + hi_b) / 2 if at_mm is None else float(at_mm)
    above = str(keep).lower() == "above"
    got = section_faces(P, cells, k, at, keep_above=above)
    info: dict[str, Any] = {"section": {"axis": "xyz"[k], "at_mm": round(at, 4), "kept": "above" if above else "below",
                                        "elements": got["cells"], "faces_on_cut": int(got["cut"].sum())}}
    if not len(got["tris"]):
        return png(np.tile(BG, (height, width, 1))), {**info, "note": "nothing on the kept side of the plane"}
    if basis is None:
        from meshpipeline.engineer.scene import view_basis
        mid = (np.asarray(scene.box[:3], float) + np.asarray(scene.box[3:], float)) / 2
        mid[k] = at
        d = np.zeros(3)
        d[k] = -1.0 if above else 1.0                    # from the side that was cut away
        side = np.array([0.35, -0.35, 0.3])
        side[k] = 0.0
        view = d + side
        view /= np.linalg.norm(view)
        eye = mid + view * float(scene.diag) * 1.5
        basis = view_basis({"eye": list(eye), "target": list(mid), "up": [0, 0, 1] if k != 2 else [0, 1, 0]},
                           scene.box)
        basis["source"] = f"looking at the cut face across {'xyz'[k].upper()} at {at:.4g} mm"
    size = got["size"][got["cell"]]
    lo, hi = float(np.percentile(got["size"], 1)), float(np.percentile(got["size"], 99))
    hi = max(hi, lo * 1.01)
    colours = _size_colour(size, lo, hi)
    T = got["tris"]
    cv = Canvas(basis, P[np.unique(T)], width, height)
    cv.triangles(P, T, colours, np.full(len(T), -1, dtype=np.int64))
    # the element edges (a quad's diagonal left out: it is not an element edge)
    Fd = got["faces"]
    q = Fd[:, 3] >= 0
    e = np.vstack([Fd[:, [0, 1]], Fd[:, [1, 2]], Fd[~q][:, [2, 0]], Fd[q][:, [2, 3]], Fd[q][:, [3, 0]]])
    e = np.unique(np.sort(e, axis=1), axis=0)
    cv.lines(P[e[:, 0]], P[e[:, 1]], LINE, 1, basis["diag"] * 2e-3)
    scale_strip(cv.img, lo, hi)
    info.update(view=basis["source"],
                colour_scale=f"deep blue = {lo:.3g} mm elements, yellow = {hi:.3g} mm (log scale)",
                how="whole elements on the kept side; the faces on the plane are the elements cut through")
    return png(cv.img), info
