# Responsibility: A part read from triangles that gmsh could not mesh is given a new surface made straight from its
#   triangles (Mmg's surface remesher), face numbers kept, for the volume to be filled inside.
# Boundaries: runs inside a gmsh child, on a closed surface only, and only after gmsh's own way failed (it makes smooth
#   faces out of the triangles first, and that is what fails). The new surface is used only when it is closed, does not
#   cross itself and holds the part's volume; else the triangles as they are; else nothing is changed.
# Collaborates with: cad/alpha_wrap/remesh (the mmgs program and its files), engineer/surface_cross (the crossing
#   checks), engineer/routes/gmsh_fea (the build made again).
from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import surface_detail as DETAIL
from meshpipeline.engineer import surface_refill as FILL

#: the size grows by this much from one edge to the next
GRADE = 1.4
#: the volume may move by this share (a thin fin of a hundred-millimetre part moves it by a hundredth); the move is said
VOLUME_SHARE = 0.02
#: the part's box may move by this share of its diagonal: a spike or a thin end lost costs hardly any volume
BOX_SHARE = 5e-3
#: the surface a build was filled in, kept in its folder for the next try
KEPT = "remeshed.npz"
CLOSED = "; and mended where the volume mesher stopped on it"
#: triangles flatter than this share of the diagonal are taken out before the remesh, their neighbours closing over them
#: (never past FLAT_OFF of the closest any face is held: on a large part the diagonal's share is a small hole's edge)
FLAT_SHARE = 1e-5
FLAT_OFF = 0.05
#: elements round a full circle when nothing else is asked (the size field's own number, engineer/gmsh_sizes)
POINTS_PER_CIRCLE = 12.0
#: each face that crosses or lost something is held this much closer on the next try
CLOSER = 0.5


def crossings(xyz: np.ndarray, tri: np.ndarray) -> int:
    """How many pairs of triangles pass through or lie on each other."""
    return len(FILL.crossing_pairs(xyz, tri))


def volume(xyz: np.ndarray, tri: np.ndarray) -> float:
    p = xyz[tri] - xyz.mean(axis=0)
    return float(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])).sum() / 6.0)


def closed(tri: np.ndarray) -> bool:
    e = np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    return len(e) > 0 and bool((np.unique(e, axis=0, return_counts=True)[1] == 2).all())


def _box(xyz: np.ndarray, tri: np.ndarray) -> np.ndarray:
    p = xyz[np.unique(tri)]
    return np.array([p.min(axis=0), p.max(axis=0)])


def _sound(xyz: np.ndarray, tri: np.ndarray, was: float, box: np.ndarray | None = None) -> str:
    """'' when a volume can be filled inside, else why not."""
    if not closed(tri):
        return "it does not close"
    n = crossings(xyz, tri)
    if n:
        return f"it crosses itself at {n} place(s)"
    now = volume(xyz, tri)
    if abs(now - was) > VOLUME_SHARE * abs(was):
        return f"its volume moved by {100 * (now / was - 1):+.1f}%"
    if box is not None:
        off = float(np.abs(_box(xyz, tri) - box).max())
        if off > BOX_SHARE * float(np.linalg.norm(box[1] - box[0])):
            return f"its outermost points moved by {off:.3g} mm"
    return ""


def _mend_words(did: dict[str, Any]) -> str:
    from meshpipeline.engineer.surface_cross import slits_words
    slits = f"; {slits_words(did['slits'])}" if did.get("slits") else ""
    if not did["spots"]:
        return slits
    return slits + (f"; where it crossed itself, {did['spots']} small spot(s), {100 * did['cut_share']:.2g}% of its area, were "
            "cut out and closed again" + (f", at most {did['off']:.2g} mm off the triangles" if did.get("off") else ""))


#: said of what was cut out with a crossing
NOT_IN_IT = "NOT IN IT: "


def _cut_words(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, cut: np.ndarray) -> str:
    if not len(cut):
        return ""
    c, wide = xyz[tri[cut]].mean(axis=1), np.ptp(xyz[np.unique(tri[cut])], axis=0)
    on = ", ".join(f"F{k}" for k in np.unique(face[cut]).tolist()[:6])
    return (f"; {NOT_IN_IT}{len(cut)} small place(s) of {on} cut out with the crossings there, the first near "
            f"({c[0][0]:.4g}, {c[0][1]:.4g}, {c[0][2]:.4g})" + (f", all within {float(np.linalg.norm(wide)):.3g} mm" if len(cut) > 1 else ""))


def _tidy(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, flat: float
          ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """TRIANGLES OF NO AREA (mesh hunt, 22 Dec: pieces joined into one surface leave them along every seam, and the
    remesher turns the whole surface away for one): the surface with its edges shorter than `flat` (mm)
    drawn together and its flat triangles flipped away (manifold3d's simplify), face numbers kept. None when there is
    none such, or what comes out does not close, holds another volume or crosses itself more. Never raises."""
    p = xyz[tri]
    longest = np.linalg.norm(p - p[:, [1, 2, 0]], axis=2).max(axis=1)
    height = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / np.maximum(longest, 1e-300)
    if not (height < flat).any():
        return None
    try:
        import manifold3d as M

        made = M.Manifold(M.Mesh64(np.asarray(xyz, np.float64), np.asarray(tri, np.uint64),
                                   face_id=np.asarray(face, np.uint64)))
        out = made.simplify(flat).to_mesh64()
        q, t, f = (np.asarray(out.vert_properties)[:, :3], np.asarray(out.tri_verts).astype(int),
                   np.asarray(out.face_id).astype(int))
        was = volume(xyz, tri)
        if len(f) == len(t) and closed(t) and abs(volume(q, t) - was) <= 1e-3 * abs(was) and (
                crossings(q, t) <= crossings(xyz, tri)):
            return q, t, f
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the triangles as they are
        print(f"surface remesh: its flat triangles stay ({type(exc).__name__}: {str(exc)[:120]})", flush=True)
    return None


#: long edges are not cut into more triangles than this
CUT_MAX = 400_000


def _halved(p: np.ndarray, t: np.ndarray, f: np.ndarray, ends: np.ndarray, of: np.ndarray, far: np.ndarray
            ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The edges `far` (of `ends`, each triangle's three in `of`) cut in half, and the triangles beside them with them."""
    mid = np.full(len(ends), -1, dtype=np.int64)
    mid[far] = len(p) + np.arange(int(far.sum()))
    p = np.vstack([p, 0.5 * (p[ends[far, 0]] + p[ends[far, 1]])])
    m = mid[of]
    n = (m >= 0).sum(axis=1)
    new, own = [t[n == 0]], [f[n == 0]]
    k = np.flatnonzero(n == 1)
    s = (m[k] >= 0).argmax(axis=1)
    a, b, c = (t[k, (s + i) % 3] for i in range(3))
    x = m[k, s]
    new += [np.stack([a, x, c], 1), np.stack([x, b, c], 1)]
    own += [f[k]] * 2
    k = np.flatnonzero(n == 2)                      # (a-b and b-c cut, c-a whole: the shorter diagonal closes it)
    s = ((m[k] < 0).argmax(axis=1) + 1) % 3
    a, b, c = (t[k, (s + i) % 3] for i in range(3))
    x, y = m[k, s], m[k, (s + 1) % 3]
    xc = (np.linalg.norm(p[x] - p[c], axis=1) <= np.linalg.norm(p[a] - p[y], axis=1))[:, None]
    new += [np.stack([x, b, y], 1), np.where(xc, np.stack([a, x, c], 1), np.stack([a, x, y], 1)),
            np.where(xc, np.stack([x, y, c], 1), np.stack([a, y, c], 1))]
    own += [f[k]] * 3
    k = np.flatnonzero(n == 3)
    (a, b, c), (x, y, z) = t[k].T, m[k].T
    new += [np.stack(q, 1) for q in ((a, x, z), (x, b, y), (z, y, c), (x, y, z))]
    own += [f[k]] * 4
    t, f = np.concatenate(new), np.concatenate(own)
    return p, t, f


def _edge_list(p: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(the edges, each triangle's three among them, how long each is)."""
    e = np.sort(np.stack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]], axis=1).reshape(-1, 2), axis=1)
    ends, of = np.unique(e, axis=0, return_inverse=True)
    return ends, np.asarray(of).reshape(-1, 3), np.linalg.norm(p[ends[:, 0]] - p[ends[:, 1]], axis=1)


def _cut_long(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, size: float
              ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every edge longer than `size` cut in half, again and again, the triangles beside it with it: the same surface
    exactly, in triangles no longer than the mesh asked. An aerofoil drawn as strips 1,000 mm long and 1 mm wide came out
    of the remesher crossing itself in every triangle; it starts from these instead. The surface as it came when it would
    take more than CUT_MAX."""
    p, t, f = xyz, tri, face
    while True:
        ends, of, long = _edge_list(p, t)
        far = long > size
        if not far.any():
            return p, t, f
        p, t, f = _halved(p, t, f, ends, of, far)
        if len(t) > max(CUT_MAX, 2 * len(tri)):
            return xyz, tri, face


#: the sizes asked are read this closely over a triangle, as a share of the size everywhere else: what is asked finer at a
#: place grows from it, so it reaches farther than this
ASKED_STEP = 0.5
#: ... at no more points than this at once: past it they are read farther apart, which is said
ASKED_MAX = 4_000_000


def _asked_on(p: np.ndarray, t: np.ndarray, face: np.ndarray, sizes: DETAIL.Sizes, step: float) -> tuple[np.ndarray, bool]:
    """The least size asked anywhere on each triangle, read at points `step` apart all over it: a triangle of the CAD
    kernel's or of a file may span the whole part, with the place asked fine in its middle and none of its edges near
    (22 Dec: a finer size in a ball on a plate's face was lost). (.., whether they were as close as `step`)."""
    c = p[t]
    long = np.linalg.norm(c - c[:, [1, 2, 0]], axis=2)
    first = long.argmax(axis=1)
    a, b, top = (c[np.arange(len(t)), (first + k) % 3] for k in range(3))
    long = long.max(axis=1)
    high = np.linalg.norm(np.cross(b - a, top - a), axis=1) / np.maximum(long, 1e-300)
    near = float(((long / step + 2) * (high / step + 2)).sum())
    wide = step * max(1.0, (near / ASKED_MAX) ** 0.5)
    rows = np.ceil(high / wide).astype(np.int64) + 1                # (lines of points beside the longest edge)
    of = np.repeat(np.arange(len(t)), rows)
    up = (np.arange(len(of)) - np.repeat(np.cumsum(rows) - rows, rows)) / (rows[of] - 1).clip(1)
    n = np.ceil(long[of] * (1.0 - up) / wide).astype(np.int64) + 1
    row = np.repeat(np.arange(len(of)), n)
    along = (np.arange(len(row)) - np.repeat(np.cumsum(n) - n, n)) / (n[row] - 1).clip(1) * (1.0 - up[row])
    at, up = of[row], up[row]
    points = a[at] + along[:, None] * (b - a)[at] + up[:, None] * (top - a)[at]
    want = np.full(len(t), np.inf)
    np.minimum.at(want, at, np.asarray(sizes(points, face[at]), dtype=float))
    return want, wide <= 1.01 * step


def _cut_fine(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, sizes: DETAIL.Sizes, size: float
              ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, bool]:
    """The triangles on which a finer size is asked cut until none is longer than what is asked on it, whatever the
    triangles were like. (points, triangles, the face of each, the triangle each was cut from, whether all of it could be
    done)."""
    p, t, k = xyz, tri, np.arange(len(tri))
    want, whole = _asked_on(p, t, face, sizes, ASKED_STEP * size)
    while True:
        ends, of, long = _edge_list(p, t)
        least = np.full(len(ends), np.inf)
        np.minimum.at(least, of.ravel(), np.repeat(want, 3))
        far = (least < 0.99 * size) & (long > least)
        if not far.any():
            return p, t, face[k], k, whole
        q, u, was = _halved(p, t, np.arange(len(t)), ends, of, far)
        if len(u) > max(CUT_MAX, 2 * len(tri)):
            return p, t, face[k], k, False
        cut = np.bincount(was, minlength=len(t))[was] > 1
        p, t, k, want = q, u, k[was], want[was]
        want[cut], close = _asked_on(p, t[cut], face[k[cut]], sizes, ASKED_STEP * size)
        whole &= close


#: a crossing's triangles are cut to these shares of the size asked before they are taken out, when that is needed
MEND_CUTS = (0.2, 0.1)
#: past this many triangles, or crossings, the smaller cuts are not tried: each is a search of the whole surface
MEND_CUT_MAX, MEND_CROSSED_MAX = 100_000, 1_000


def _off(xyz: np.ndarray, tri: np.ndarray, p: np.ndarray, new: np.ndarray) -> float:
    """How far the triangles `new` of the points p stand off the surface (xyz, tri), at their middles and edge middles."""
    from meshpipeline.engines.shell_places import tri_dist

    if not len(new):
        return 0.0
    c = p[new]
    at = np.vstack([c.mean(axis=1), 0.5 * (c[:, 0] + c[:, 1]), 0.5 * (c[:, 1] + c[:, 2]), 0.5 * (c[:, 2] + c[:, 0])])
    return float(tri_dist(at, xyz[tri]).max())


def _new(t: np.ndarray, u: np.ndarray) -> np.ndarray:
    """The triangles of t that are not in u."""
    had = {tuple(sorted(x)) for x in u.tolist()}
    return np.array([x for x in t.tolist() if tuple(sorted(x)) not in had], dtype=np.int64).reshape(-1, 3)


def _mend_drawn(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, pairs: np.ndarray, near: float, size: float
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """The crossings of the triangles as drawn, cut out and closed: (points, triangles, faces, what was done, with "off",
    how far the new triangles stand off the old). What is cut out is whole triangles, so on a coarse surface it is much
    more than the crossing (mesh hunt, 22 Dec: a cyclist of 594 triangles had the neck bridged, 28 mm off): when it
    stands off by more than `near`, the triangles that cross are cut smaller first, and the nearest result is kept."""
    was = volume(xyz, tri)
    t, f, did = FILL.mend(xyz, tri, face, pairs)
    if len(tri) > MEND_CUT_MAX or len(pairs) > MEND_CROSSED_MAX:
        return xyz, t, f, did
    # (nothing cut out: whole triangles there are too much of the surface to take, which smaller ones are not)
    did["off"] = _off(xyz, tri, xyz, _new(t, tri))
    best = (xyz, t, f, did)
    for share in MEND_CUTS:
        if best[3]["off"] <= near and not best[3]["left"]:
            break
        p, u, g = xyz, tri, face
        for _ in range(20):
            now = FILL.crossing_pairs(p, u)
            ends, of, long = _edge_list(p, u)
            far = np.zeros(len(ends), dtype=bool)
            far[of[np.unique(now)].ravel()] = True
            far &= long > share * size
            if not far.any() or len(u) > 2 * MEND_CUT_MAX:
                break
            p, u, g = _halved(p, u, g, ends, of, far)
        t, f, did = FILL.mend(p, u, g, now)
        if not closed(t) or did["left"] > best[3]["left"] or abs(volume(p, t) - was) > VOLUME_SHARE * abs(was):
            continue
        did["off"] = _off(xyz, tri, p, _new(t, u))
        if did["left"] < best[3]["left"] or did["off"] < best[3]["off"]:
            best = (p, t, f, did)
    return best


#: the remesher takes no more faces than this with a distance of their own (MMG5_LPARMAX)
OWN_MAX = 200


def _off_rows(off: dict[int, float]) -> tuple[float, dict[int, float]]:
    """(the distance every face is held to, the faces with one of their own): a part has more faces than the remesher
    takes distances for (22 Dec: 261 and 220 on two real parts, and it stopped). No face is ever held looser than it
    asks; the ones without a row are held closer."""
    order = sorted(off, key=lambda k: off[k])
    n, v = len(order), np.log([off[k] for k in order])
    w = max(1, n - OWN_MAX)                                         # (so many go without: the ones most alike)
    spread = v[w - 1:] - v[:n - w + 1]
    start = int(np.flatnonzero(spread <= spread.min() + 1e-12)[-1])
    rest = off[order[start]]
    return rest, {k: off[k] for k in order[:start] + order[start + w:] if off[k] != rest}


def _mmgs(folder: Path, xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, size: np.ndarray, off: dict[int, float],
          fold: float, least: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One run of the remesher: the size wanted at each point, how far each face may be stood off, the turn past which a
    fold is kept. It runs as long as it moves (cad/alpha_wrap/watched: no clock)."""
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    names, of = np.unique(face, return_inverse=True)            # (the remesher's own numbers: 1, 2, ...)
    MMG._write_medit(folder / "in.mesh", xyz, tri, np.asarray(of).ravel() + 1)
    with open(folder / "in.sol", "w") as fh:
        fh.write(f"MeshVersionFormatted 2\n\nDimension 3\n\nSolAtVertices\n{len(xyz)}\n1 1\n\n")
        np.savetxt(fh, size, fmt="%.9g")
        fh.write("\nEnd\n")
    most = float(size.max())
    rest, own = _off_rows({k: off[n] for k, n in enumerate(names.tolist())})
    rows = [f"{k + 1} Triangles {least:.9g} {most:.9g} {far:.9g}\n" for k, far in own.items()]
    if rows:
        (folder / "in.mmgs").write_text(f"Parameters\n{len(rows)}\n\n" + "".join(rows))
    cmd = [MMG.mmgs_binary(), "-in", "in.mesh", "-sol", "in.sol", "-out", "out.mesh", "-hmax", f"{most:.9g}",
           "-hmin", f"{least:.9g}", "-hausd", f"{rest:.9g}", "-hgrad", str(GRADE), "-ar", f"{fold:g}", "-v", "1"]
    code = MMG.run_mmgs(cmd, folder, "mmgs.log", then="so the surface was made another way")
    if code != 0 or not (folder / "out.mesh").is_file():
        raise RuntimeError(f"exit {code}")
    p, t, ref = MMG._read_medit_refs(folder / "out.mesh")
    return p, t, names[ref - 1]


def _carried(xyz: np.ndarray, size: np.ndarray, p: np.ndarray, most: float) -> np.ndarray:
    """The sizes of the points of a surface at the points of the same surface cut finer (the old points come first)."""
    if len(p) == len(xyz):
        return size
    from scipy.spatial import cKDTree

    d, k = cKDTree(xyz).query(p)
    return np.minimum(size[k] + (GRADE - 1.0) * d, most)


#: what a try made: (points, triangles, faces, words) when it can be used, else None; why not; how many places are wrong;
#: the faces they are on (none: all of them), and whether it is another skin they met there
Judged = tuple[tuple[Any, ...] | None, str, float, dict[int, bool]]


def tries(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, size: float, detail: DETAIL.Detail,
          judge: Callable[..., Judged], *, off: float | None = None, fold: float | None = None) -> tuple[Any, ...]:
    """The surface remeshed until `judge` takes it: where a try crosses itself or lost something, those faces are held
    closer; when that does not help, its long triangles are cut to the size first, then the other kind of fold is kept. A
    change is made again while it leaves at most half the faults, and the tries end when no change helps: no clock and no
    count. `off`, `fold`: Opus's own choice (engineer/spot), tried as asked and nothing else. Raises ValueError."""
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    if not MMG.mmgs_binary():
        raise ValueError("the surface remesher is not on this machine")
    held = dict.fromkeys(detail.off, float(off)) if off else dict(detail.off)
    turns = [float(fold)] if fold else list(detail.folds)
    changes = [] if off or fold else ["closer", "cut", "fold"]
    x, u, g, want, turn = xyz, tri, face, detail.size, turns[0]
    best, why, last = np.inf, [], ""
    while True:
        print(f"surface remesh: {len(u)} triangles, {want.min():.4g} to {want.max():.4g} mm across, {min(held.values()):.3g} "
              f"to {max(held.values()):.3g} mm off, folds over {turn:.3g} deg kept", flush=True)
        try:
            with tempfile.TemporaryDirectory(prefix="surface_remesh_") as d:
                p, t, f = _mmgs(Path(d), x, u, g, want, held, turn, detail.least)
            got, bad, n, at = judge(p, t, f, held, turn)
            if got is not None:
                return got
        except (RuntimeError, OSError, ValueError) as exc:
            bad, n, at = f"the remesher stopped ({str(exc)[:160]})", np.inf, {}
        print(f"surface remesh: not used, {bad}", flush=True)
        why.append(bad)
        if last and np.isfinite(n) and n <= 0.5 * best:      # (a remesher that stopped got nowhere)
            changes.insert(0, "closer")             # (the last change got somewhere)
        best, last = min(best, n), ""
        while changes and not last:
            last = changes.pop(0)
            if last == "closer":
                was = dict(held)
                for k, met in (at or dict.fromkeys(held, False)).items():
                    held[k] = min(held[k], max(min(CLOSER * held[k], detail.wall.get(k, np.inf) if met else np.inf),
                                               detail.closest[k]))
                if held == was:
                    last = ""                       # (already as close as an element can show)
            elif last == "cut":
                q, v, h = _cut_long(xyz, tri, face, size)
                if len(v) > len(tri):
                    x, u, g, want = q, v, h, _carried(xyz, detail.size, q, size)
                else:
                    last = ""                       # (nothing to cut, or too much)
            elif len(turns) > 1:
                turn = turns[1]
            else:
                last = ""
        if not last:
            raise ValueError("; ".join(dict.fromkeys(why)))


def remesh(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, size: float, *, raw: bool = False, drawn: bool = True,
           sizes: DETAIL.Sizes | None = None, points_per_circle: float = POINTS_PER_CIRCLE, off: float | None = None,
           fold: float | None = None) -> tuple[Any, ...]:
    """(points, triangles, the face of each, how) of a surface at most `size` across, and as fine as `sizes` asks where
    it asks finer, that a volume can be filled in. `raw`: the triangles as drawn, their crossings mended; `drawn`: whether
    those may be the answer when no remesh holds; `off` (mm), `fold` (degrees): Opus's own choice in place of what is
    measured (engineer/surface_detail). Raises ValueError with the reason when there is none."""
    from meshpipeline.cad.thin_features import measure_from_triangles

    was = volume(xyz, tri)
    if not closed(tri):
        raise ValueError("the triangles do not close")
    if sizes is None:
        def sizes(at: np.ndarray, _on: np.ndarray) -> np.ndarray:
            return np.full(len(at), float(size))
    diag = float(np.linalg.norm(np.ptp(xyz, axis=0)))

    def measured(x: np.ndarray, t: np.ndarray, f: np.ndarray) -> DETAIL.Detail:
        wall = np.asarray(measure_from_triangles(x[t], wet_sides=np.ones(len(t), np.int8)).thickness_m, dtype=float)
        wall[~(wall > 1e-6 * diag)] = np.inf
        return DETAIL.Detail(x, t, f, sizes, points_per_circle=points_per_circle, walls=wall)
    detail = measured(xyz, tri, face)
    tidy = _tidy(xyz, tri, face, min(FLAT_SHARE * diag, FLAT_OFF * min(detail.off.values())))
    if tidy is not None:
        print(f"surface remesh: {len(tri) - len(tidy[1])} flat triangle(s) taken out", flush=True)
        xyz, tri, face = tidy
    mended = ""
    pairs = FILL.crossing_pairs(xyz, tri)
    if len(pairs):                                  # the triangles as drawn cross at places: those are mended first
        p2, t2, f2, did = _mend_drawn(xyz, tri, face, pairs, max(detail.off.values()), size)
        if closed(t2) and did["left"] < len(pairs) and abs(volume(p2, t2) - was) <= VOLUME_SHARE * abs(was):
            xyz, tri, face, mended = p2, t2, f2, _mend_words(did)
        print(f"surface remesh: as drawn it crosses itself at {len(pairs)} place(s); mended: {did}", flush=True)
    why = ""
    if not raw:
        x, u, g, of, whole = _cut_fine(xyz, tri, face, sizes, size)
        note = "" if whole else ("; the finest sizes asked are so small against this part that they may be reached only "
                                 "in part")
        if tidy is not None or mended:
            detail = measured(xyz, tri, face)
        if len(u) > len(tri):
            detail = DETAIL.Detail(x, u, g, sizes, points_per_circle=points_per_circle, whole=(detail, of))

        def judge(p: np.ndarray, t: np.ndarray, f: np.ndarray, held: dict[int, float], turn: float) -> Judged:
            crossed = FILL.crossing_pairs(p, t)
            again, n, came = mended, len(crossed), t
            if n or not closed(t):
                hit = np.unique(crossed)
                area = FILL._areas(p, t)
                if float(area[hit].sum()) > FILL.AREA_SHARE * float(area.sum()):
                    # (more than a mend may cut out: none is tried)
                    return None, f"it crosses itself at {n} place(s)", float(n), dict.fromkeys(np.unique(f[hit]).tolist(), True)
                t, f, did = FILL.mend(p, t, f, crossed)
                again = _mend_words(did) or mended
                print(f"surface remesh: it crossed itself at {n} place(s); mended: {did}", flush=True)
            bad = _sound(p, t, was)
            if bad:
                left = FILL.crossing_pairs(p, t)
                return None, bad, float(len(left)) or np.inf, dict.fromkeys(np.unique(f[np.unique(left)]).tolist(), True)
            gone = DETAIL.lost(x, u, detail, p, t)
            if len(gone) and t is not came:
                # (what went with the crossings cut out is the mend's doing, which has its own limits: said, and no
                # smaller distance brings it back - 22 Dec: two triangles of 6,087, and the whole part was wrapped)
                cut = np.setdiff1d(gone, DETAIL.lost(x, u, detail, p, came))
                gone = np.setdiff1d(gone, cut)
                again += _cut_words(x, u, g, cut)
            if len(gone):
                at = dict.fromkeys(np.unique(g[gone]).tolist(), False)
                c = x[u[gone[0]]].mean(axis=0)
                return None, (f"{len(gone)} of its triangles, near ({c[0]:.4g}, {c[1]:.4g}, {c[2]:.4g}), were lost"
                              ), float(len(gone)), at
            finest = float(detail.size.min())
            across = f"{finest:.3g} to {size:.3g} mm" if finest < 0.99 * size else f"at most {size:.3g} mm"
            return (p, t, f, (f"its surface was meshed again straight from its triangles ({len(t):,} triangles, {across} "
                              f"across and {min(held.values()):.2g} to {max(held.values()):.2g} mm off them, every fold "
                              f"over {turn:.0f} degrees kept as an edge{again}{note}; every "
                              f"{'other ' if NOT_IN_IT in again else ''}feature of the triangles is still there; its volume moved by {100 * (volume(p, t) / was - 1):+.2g}%)")), "", 0.0, {}
        try:
            return tries(x, u, g, size, detail, judge, off=off, fold=fold)
        except ValueError as exc:
            why = str(exc)
    bad = _sound(xyz, tri, was)
    if not bad and (drawn or raw):
        return xyz, tri, face, f"its volume was filled inside its own {len(tri):,} triangles{mended or ', as they are'}"
    raise ValueError("; ".join(filter(None, [why, "as drawn, " + (bad or "its triangles are the CAD's own, not a mesh")])))


#: a wrap that holds less than this share of the triangles' volume let the outside in: it is not the part
WRAP_HOLDS = 0.9
#: a piece of the wrap smaller than this share of its largest is a scrap
WRAP_SCRAP = 1e-4


def _at_its_scale(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, sizes: DETAIL.Sizes, r: float
                  ) -> tuple[np.ndarray, np.ndarray]:
    """The wrap meshed again once, no closer than its own accuracy (half its distance `r`); the wrap as it came when that
    does not hold: its skins lie so near each other in places that a remesh pushes them together, and it never crosses
    itself."""
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    if MMG.mmgs_binary():
        try:
            detail = DETAIL.Detail(xyz, tri, face, sizes, points_per_circle=POINTS_PER_CIRCLE)
            one = np.ones(len(tri), dtype=np.int64)
            with tempfile.TemporaryDirectory(prefix="surface_remesh_") as d:
                p, t, f = _mmgs(Path(d), xyz, tri, one, np.maximum(detail.size, r), {1: 0.5 * r}, detail.folds[0], r)
            pairs = FILL.crossing_pairs(p, t)
            if len(pairs) or not closed(t):
                t, f, _did = FILL.mend(p, t, f, pairs)
            bad = _sound(p, t, volume(xyz, tri), _box(xyz, tri))
            if not bad:
                return p, t
            print(f"surface remesh: the wrap stays as it came, {bad} when meshed again", flush=True)
        except (RuntimeError, OSError, ValueError) as exc:
            print(f"surface remesh: the wrap stays as it came ({type(exc).__name__}: {str(exc)[:120]})", flush=True)
    bad = _sound(xyz, tri, volume(xyz, tri))
    if bad:
        raise ValueError(f"the wrap: {bad}")
    return xyz, tri


def wrapped(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, size: float, *, sizes: DETAIL.Sizes | None = None,
            distance: float | None = None) -> tuple[Any, ...]:
    """THE LAST WAY (mesh hunt, 22 Dec: a radiator and a submarine whose triangles cross themselves in hundreds of
    places): the triangles wrapped from outside as closely as the wrap goes (cad/surface_wrap, never crossing itself),
    then meshed again at its own scale (_at_its_scale); as remesh returns it, each triangle on the face it lies nearest.
    `distance` (mm): how closely, Opus's own choice; else as closely as the wrap's grid goes. Raises ValueError when the
    wrap does not hold the part."""
    from scipy.spatial import cKDTree

    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.cad.surface_wrap import wrap_distance, wrap_surface

    diag = float(np.linalg.norm(np.ptp(xyz, axis=0)))
    r = float(distance or 1000.0 * wrap_distance(diag / 1000.0))                    # (the wrap reads metres)
    w = wrap_surface(xyz[tri] / 1000.0, np.asarray([str(k) for k in face], dtype=object), distance=r / 1000.0)
    p, t = 1000.0 * np.asarray(w.verts, dtype=float), np.asarray(w.faces, dtype=np.int64)
    on, mid = np.asarray([int(k) for k in w.labels], dtype=np.int64), p[t].mean(axis=1)
    was, got = abs(volume(xyz, tri)), abs(volume(p, t))
    if got < WRAP_HOLDS * was:
        raise ValueError(f"the wrap holds {100 * got / was:.0f}% of the volume the triangles show")
    # (the skins the outside reached alone, scraps aside: what lies inside another is inside the part)
    comp, vol, depth = TS.pieces(p, t)
    whole = (np.asarray(depth) == 0) & (np.abs(vol) > WRAP_SCRAP * np.abs(vol).max())
    t, on, mid = t[whole[comp]], on[whole[comp]], mid[whole[comp]]
    p, t = _at_its_scale(p, t, on, sizes or (lambda at, _on: np.full(len(at), float(size))), r)
    f = on[cKDTree(mid).query(p[t].mean(axis=1))[1]]
    return p, t, f, (f"its triangles cross each other in too many places to mend, so they were wrapped in a closed skin "
                     f"lying up to {r:.3g} mm outside them and that was meshed ({len(t):,} triangles; it holds "
                     f"{100 * (got / was - 1):+.1f}% against the volume your triangles hold): sharp edges are rounded "
                     "by about that much and gaps narrower than twice that are closed. Repairing the file where its "
                     "pieces run through each other gives an exact mesh")


def keep(folder: Path | None, p: np.ndarray, t: np.ndarray, f: np.ndarray, how: str) -> None:
    if folder is not None:
        np.savez(folder / KEPT, p=p, t=t, f=f, how=how)


def kept(folder: Path | None, places: list[list[float]]) -> tuple[Any, ...] | None:
    """The surface the last build of this folder was filled in, opened and closed again round `places` (where the volume
    mesher stopped); None when there is none."""
    if folder is None or not places or not (folder / KEPT).exists():
        return None
    with np.load(folder / KEPT) as z:
        p, t, f, how = z["p"], z["t"], z["f"], str(z["how"])
    t2, f2, did = FILL.mend_at(p, t, f, np.array(places))
    print(f"surface remesh: opened and closed again where the volume mesher stopped: {did}", flush=True)
    bad = _sound(p, t2, volume(p, t))
    if bad or not (did["spots"] or did["slits"]):
        raise ValueError(bad or "the place where the volume mesher stopped could not be closed again")
    return p, t2, f2, how + ("" if CLOSED in how else CLOSED)


def replace(gmsh, size: float, *, folder: Path | None = None, places: list[list[float]] | None = None,
            raw: bool = False, drawn: np.ndarray | None = None, wrap: bool = False, sizes: DETAIL.Sizes | None = None,
            points_per_circle: float = POINTS_PER_CIRCLE, off: float | None = None, fold: float | None = None,
            only: bool = False, kept_in: Path | None = None) -> dict[str, Any]:
    """The model's faces, still standing on the triangles read, remeshed (remesh) and put back under the same numbers,
    with the volumes they bound; what was done, in words. Raises ValueError when it cannot be: the model is then as it
    was. `folder`: the surface is kept there; `places`: made from the one kept, mended there; `raw`: the triangles as
    drawn, mended, never remeshed; `wrap`: wrapped from outside first, one body (wrapped); `drawn`: the triangles read (n, 3, 3), used when gmsh's own copy of them does not close
    (it joins points a hair apart) or it made no volume of them. `sizes`: the size asked at a point of a face (finer ones reach
    the surface with it); `off`, `fold`, `only`: Opus's own choice, and no other way in its place; `kept_in`: the folder
    of the build whose surface is mended at `places`."""
    model = gmsh.model
    tags, coords, _ = model.mesh.getNodes()
    at = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    at[np.asarray(tags, dtype=np.int64)] = np.arange(len(tags))
    tris, face = [], []
    for _d, s in model.getEntities(2):
        n = np.asarray(model.mesh.getElementsByType(2, s)[1], dtype=np.int64)
        tris.append(at[n].reshape(-1, 3))
        face.append(np.full(len(n) // 3, s, dtype=np.int64))
    volumes = {v: [abs(t) for _d, t in model.getBoundary([(3, v)], combined=False, oriented=False)]
               for _d, v in model.getEntities(3)}
    xyz = np.asarray(coords, dtype=float).reshape(-1, 3)
    if drawn is not None and len(drawn) and (not volumes or not closed(np.vstack(tris))):
        xyz, t0, f0, volumes = _bodies(drawn, xyz, tris, face)
        tris, face = [t0], [f0]
    if not tris or not volumes:
        raise ValueError("the triangles hold no volume")
    if wrap:
        p, t, f, how = wrapped(xyz, np.vstack(tris), np.concatenate(face), size, sizes=sizes, distance=off)
        f, volumes = _apart(p, t, f)
    else:
        made = kept(kept_in or folder, places or [])
        if made is None and only and places:
            raise ValueError("no surface made this way is kept from the build before")
        p, t, f, how = (made
                        or remesh(xyz, np.vstack(tris), np.concatenate(face), size, raw=raw, drawn=not only, sizes=sizes,
                                  points_per_circle=points_per_circle, off=off, fold=fold))
    keep(folder, p, t, f, how)
    put(gmsh, p, t, f, volumes)
    return {"triangles": len(t), "words": how}


def put(gmsh, p: np.ndarray, t: np.ndarray, f: np.ndarray, volumes: dict[int, list[int]]) -> None:
    """The model made anew of these triangles: a face of each number in `f`, and the volumes the faces bound. A face
    number carried over from the CAD or the file can leave specks of one face inside another, whose outlines gmsh cannot
    trace ("Found single/multiply ended GEdge", a racing car's wing and a machine's body, 22 Dec): the specks then take
    the number round them, and where that is not enough each volume no other shares a face with is one face."""
    calm = _calm(p, t, f)
    alone = {v for v, ss in volumes.items() if not any(set(ss) & set(o) for w, o in volumes.items() if w != v)}
    one = f.copy()
    for v in alone:
        one[np.isin(f, volumes[v])] = min(volumes[v])
    ways = [f, *([calm] if (calm != f).any() else []), *([one] if alone else [])]
    for n, g in enumerate(ways):
        try:
            _put(gmsh, p, t, g, volumes)
            if n:
                print(f"surface remesh: {int((g != f).sum())} triangles took the face number round them", flush=True)
            return
        except Exception:  # noqa: BLE001 - the next way; the last one's error is the caller's
            if n == len(ways) - 1:
                raise


#: a speck of a face: a piece of it holding less than this share of that face's triangles
SPECK_SHARE = 0.05


def _calm(p: np.ndarray, t: np.ndarray, f: np.ndarray) -> np.ndarray:
    """The face numbers with every speck (SPECK_SHARE) given the number most of its edges border on."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    f = np.asarray(f).copy()
    e = np.sort(np.stack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]], axis=1).reshape(-1, 2), axis=1)
    _u, inv, count = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    inv = np.asarray(inv).ravel()
    order = np.argsort(inv, kind="stable")
    order = order[count[inv[order]] == 2]
    a, b = order[0::2] // 3, order[1::2] // 3
    for _ in range(3):
        same = f[a] == f[b]
        _n, comp = connected_components(coo_matrix((np.ones(int(same.sum())), (a[same], b[same])), shape=(len(t),) * 2),
                                        directed=False)
        size, of = np.bincount(comp), np.zeros(comp.max() + 1, dtype=f.dtype)
        of[comp] = f
        whole = {k: int(size[of == k].sum()) for k in np.unique(of).tolist()}
        most = {k: int(np.flatnonzero(of == k)[size[of == k].argmax()]) for k in whole}
        speck = {c for c in range(len(size)) if size[c] < SPECK_SHARE * whole[int(of[c])] and c != most[int(of[c])]}
        if not speck:
            break
        at = np.isin(comp, list(speck))
        rim = np.flatnonzero(~same & (at[a] | at[b]))
        votes: dict[int, dict[int, int]] = {}
        for x, y in ((a[rim], b[rim]), (b[rim], a[rim])):
            for c, k in zip(comp[x][at[x]].tolist(), f[y][at[x]].tolist(), strict=True):
                votes.setdefault(c, {}).setdefault(k, 0)
                votes[c][k] += 1
        for c, v in votes.items():
            f[comp == c] = max(v, key=lambda k: (v[k], -k))
    return f


def _put(gmsh, p: np.ndarray, t: np.ndarray, f: np.ndarray, volumes: dict[int, list[int]]) -> None:
    from meshpipeline.engineer.gmsh_prep import MADE
    model = gmsh.model
    used, t = np.unique(t, return_inverse=True)
    p, t = p[used], np.asarray(t).reshape(-1, 3)
    name = model.getCurrent()
    model.remove()
    model.add(name)
    done = np.zeros(len(p), dtype=bool)
    for s in np.unique(f).tolist():
        model.addDiscreteEntity(2, s)
        mine = np.unique(t[f == s])
        new = mine[~done[mine]]
        done[new] = True
        model.mesh.addNodes(2, s, (new + 1).tolist(), p[new].ravel().tolist())
    for s in np.unique(f).tolist():
        model.mesh.addElementsByType(s, 2, [], (t[f == s] + 1).ravel().tolist())
    # (never cut into simply connected pieces: a face in two islands must keep its one number)
    model.mesh.createTopology(False, True)
    for v, faces in volumes.items():
        loops = [model.geo.addSurfaceLoop(g) for g in _shells(p, t, f, [s for s in faces if (f == s).any()])]
        model.geo.addVolume(loops, v)
    model.geo.synchronize()
    model.setAttribute(MADE, ["1"])         # (its real surface, never to be made again from these faces)


def _bodies(drawn: np.ndarray, near: np.ndarray, tris: list[np.ndarray], face: list[np.ndarray]
            ) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[int, list[int]]]:
    """(points, triangles, the face of each, {volume: its faces}) of the triangles as read: each keeps the number of the
    face gmsh put it on where that face lies on one piece, and each piece not inside another bounds a volume, with the
    pieces just inside it as its hollows."""
    from scipy.spatial import cKDTree

    from meshpipeline.cad import triangle_solid as TS

    xyz, t = TS.weld(drawn)
    own = np.concatenate(face)[cKDTree(near[np.vstack(tris)].mean(axis=1)).query(xyz[t].mean(axis=1))[1]]
    own, volumes = _apart(xyz, t, own)
    return xyz, t, own, volumes


def _apart(xyz: np.ndarray, t: np.ndarray, own: np.ndarray) -> tuple[np.ndarray, dict[int, list[int]]]:
    """(the face of each triangle, {volume: its faces}) with no face on two pieces and a volume to each piece that lies
    in no other, the pieces just inside it its hollows."""
    from meshpipeline.cad import triangle_solid as TS

    comp, _vol, depth = TS.pieces(xyz, t)
    # one number per (face, piece): the first piece on a face keeps its number
    pair, inv = np.unique(np.column_stack([own, comp]), axis=0, return_inverse=True)
    tag = pair[:, 0].copy()
    again = np.concatenate([[False], pair[1:, 0] == pair[:-1, 0]])
    tag[again] = int(own.max()) + 1 + np.arange(int(again.sum()))
    own = tag[np.asarray(inv).ravel()]
    of = [np.unique(own[comp == c]).tolist() for c in range(len(depth))]
    lo, hi = (np.array([g(xyz[t[comp == c]].reshape(-1, 3), axis=0) for c in range(len(depth))]) for g in (np.min, np.max))
    volumes: dict[int, list[int]] = {}
    at: dict[int, int] = {}
    for c in np.flatnonzero(np.asarray(depth) % 2 == 0).tolist():
        at[c] = len(volumes) + 1
        volumes[at[c]] = list(of[c])
    for c in np.flatnonzero(np.asarray(depth) % 2 == 1).tolist():
        round_it = [k for k in at if depth[k] == depth[c] - 1 and (lo[k] <= lo[c]).all() and (hi[k] >= hi[c]).all()]
        if round_it:
            volumes[at[min(round_it, key=lambda k: float(np.prod(hi[k] - lo[k])))]] += of[c]
    return own, volumes


#: loose pieces that together hold more than this share of the part's volume are not left out
LOOSE_SHARE = 0.01


def drop_loose(gmsh) -> str:
    """TRIANGLES NO ELEMENT STANDS ON (mesh hunt, 22 Dec: a bicycle of 208,148 triangles was meshed and then not
    delivered, its files stopping on 4,074 triangles of small loose pieces the volume mesher had passed over): taken out
    of the surface - they bound nothing - and what they held said; '' when there are none. Raises RuntimeError when they
    held more than LOOSE_SHARE of the part."""
    from meshpipeline.cad import triangle_solid as TS

    mesh = gmsh.model.mesh
    tets, own = [], []
    for _d, v in gmsh.model.getEntities(3):
        for kind, corners in ((4, 4), (11, 10)):
            n = np.asarray(mesh.getElementsByType(kind, v)[1], dtype=np.int64).reshape(-1, corners)[:, :4]
            tets.append(n)
            own.append(np.full(len(n), v))
    c, own = np.vstack(tets or [np.empty((0, 4), np.int64)]), np.concatenate(own or [np.empty(0, int)])
    if not len(c) or any(k not in (4, 11) for _d, v in gmsh.model.getEntities(3) for k in mesh.getElementTypes(3, v)):
        return ""
    sides = np.sort(np.vstack([c[:, [0, 1, 2]], c[:, [0, 1, 3]], c[:, [0, 2, 3]], c[:, [1, 2, 3]]]), axis=1)
    rows: list[tuple[int, np.ndarray, np.ndarray]] = []
    for _d, f in gmsh.model.getEntities(2):
        for kind, corners in ((2, 3), (9, 6)):
            tags, n = mesh.getElementsByType(kind, f)[:2]
            if len(tags):
                rows.append((f, np.asarray(tags), np.asarray(n, dtype=np.int64).reshape(-1, corners)[:, :3]))
    if not rows:
        return ""
    tri = np.vstack([n for _f, _t, n in rows])
    _u, at = np.unique(np.vstack([sides, np.sort(tri, axis=1)]), axis=0, return_inverse=True)
    at = np.asarray(at).ravel()
    k = int(at.max()) + 1
    of, uses = np.tile(own, 4), np.bincount(at[:len(sides)], minlength=k)
    low, high = np.full(k, np.iinfo(np.int64).max), np.full(k, -1)
    np.minimum.at(low, at[:len(sides)], of)
    np.maximum.at(high, at[:len(sides)], of)
    mine = at[len(sides):]
    empty = uses[mine] == 0
    loose = empty | ((uses[mine] == 2) & (low[mine] == high[mine]))      # (no element, or the same solid on both sides)
    if not loose.any():
        return ""
    tags, xyz, _ = mesh.getNodes()
    where = np.zeros((int(np.max(tags)) + 1, 3))
    where[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
    e = where[c]
    whole = float(np.abs(np.einsum("ij,ij->i", e[:, 1] - e[:, 0], np.cross(e[:, 2] - e[:, 0], e[:, 3] - e[:, 0]))).sum()
                  / 6.0)
    held = float(np.abs(TS.pieces(where, tri[empty])[1]).sum()) if empty.any() else 0.0
    if held > LOOSE_SHARE * whole:
        raise RuntimeError(f"3D mesh failed: pieces holding {100 * held / whole:.1f}% of the part's volume were left "
                           "empty")
    first = 0
    for f, t, _n in rows:
        out = t[loose[first:first + len(t)]]
        first += len(t)
        if len(out):
            mesh.removeElements(2, f, out.tolist())
    return (f"{int(loose.sum()):,} triangle(s) of small loose pieces inside or beside the part, holding "
            f"{100 * held / whole:.2g}% of its volume, were left out: no element stands on them")


def _shells(p: np.ndarray, t: np.ndarray, f: np.ndarray, faces: list[int]) -> list[list[int]]:
    """The faces in groups that hang together: the body's outside first (its box is the largest), then
    each sealed cavity, as gmsh takes a volume's loops."""
    left, out = {s: set(np.unique(t[f == s]).tolist()) for s in faces}, []
    while left:
        s, nodes = left.popitem()
        group = [s]
        while True:
            more = [k for k, n in left.items() if n & nodes]
            if not more:
                break
            for k in more:
                nodes |= left.pop(k)
                group.append(k)
        out.append(sorted(group))
    return sorted(out, key=lambda g: -float(np.linalg.norm(np.ptp(p[t[np.isin(f, g)].ravel()], axis=0))))
