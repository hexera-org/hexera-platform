"""A CAD part's surface made from the CAD kernel's own triangles, when gmsh cannot mesh its faces (mesh hunt, 22 Dec).

gmsh meshes each CAD face in the face's own coordinates; a face whose outline does not close there, that is "periodic"
or folds over itself stops it, however sound the solid is. The CAD kernel triangulates such a face without trouble and
its triangles meet at every edge, so the part closes. They are long and thin; each part is meshed again from them
(engineer/surface_remesh: checked closed, free of crossings, its volume and its box kept), every face and part keeping
its number. Parts that share faces are meshed as one surface, so they still share them."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import surface_detail as DETAIL
from meshpipeline.engineer import surface_remesh as REMESH

WORDS = ("gmsh could not mesh every face of this part, so its surface was made from the CAD kernel's own triangles, meshed "
         "again to the sizes asked ({n:,} triangles; the kernel's own stand at most {off:.2g} mm off the CAD); every face and part "
         "keeps its number, and the elements have straight edges")


def replace(gmsh, size: float, *, sizes: DETAIL.Sizes | None = None,
            points_per_circle: float = REMESH.POINTS_PER_CIRCLE, finest: float | None = None, way: str = "",
            off: float | None = None, fold: float | None = None, folder: Path | None = None, kept_in: Path | None = None,
            places: list[list[float]] | None = None) -> dict[str, Any]:
    """The model's CAD faces replaced by triangles as above; what was done. Raises ValueError with the reason when it
    cannot be: the model is then as it was. `sizes`: the size asked at a point of a face; `finest`: the least of them;
    `way`: Opus's own choice (engineer/spot: remeshed, as_drawn or wrapped) and no other in its place, with its `off` (mm)
    and `fold` (degrees). The surface is kept in `folder`; `kept_in`, `places`: the one kept there is opened and closed
    again at those places instead."""
    from meshpipeline.engineer.gmsh_facts import kernel_triangles

    model = gmsh.model
    box = model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(box[3:], box[:3])))
    # (as near the CAD as an element of the finest size asked is to a curve it follows)
    faces, coarse = kernel_triangles(gmsh, diag, DETAIL.sag(points_per_circle) * min(finest or size, size))
    how = {"sizes": sizes or (lambda at, _on: np.full(len(at), float(size))), "points_per_circle": points_per_circle,
           "off": off, "fold": fold}
    volumes = {v: list(dict.fromkeys(abs(t) for _d, t in model.getBoundary([(3, v)], combined=False, oriented=False)))
               for _d, v in model.getEntities(3)}
    if not volumes and way in ("", "mended"):
        raise ValueError("no closed solid")
    volumes = volumes or {1: sorted(faces)}     # (a file of loose faces, and Opus asks for a surface of them all)
    if way == "mended":
        if any(len(g) > 1 for g in _groups(volumes)):
            raise ValueError("parts that share faces are not opened again at one place: the faces they share would be lost")
        got = REMESH.kept(kept_in, places or [])
        if got is None:
            raise ValueError("no surface made this way is kept from the build before")
        p, t, f, words = got
        there = set(np.unique(f).tolist())
        REMESH.put(gmsh, p, t, f, {v: [s for s in ss if s in there] for v, ss in volumes.items()})
        REMESH.keep(folder, p, t, f, words)
        return {"triangles": len(t), "words": words}
    points, tris, own, n = [], [], [], 0
    said: list[str] = []
    for group in _groups(volumes):
        p, t, f = _group(faces, {v: volumes[v] for v in group}, size, said, how, way)
        points.append(p)
        tris.append(t + n)
        own.append(f)
        n += len(p)
    t, f = np.concatenate(tris), np.concatenate(own)
    there = set(np.unique(f).tolist())
    REMESH.put(gmsh, np.concatenate(points), t, f, {v: [s for s in ss if s in there] for v, ss in volumes.items()})
    words = ". ".join([WORDS.format(n=len(t), off=coarse),
                       *said])
    REMESH.keep(folder, np.concatenate(points), t, f, words)
    return {"triangles": len(t), "words": words}


def _groups(volumes: dict[int, list[int]]) -> list[list[int]]:
    """The volumes that hang together by faces they share."""
    left, out = dict(volumes), []
    while left:
        v, faces = left.popitem()
        group, held, grew = [v], set(faces), True
        while grew:
            more = [w for w, ss in left.items() if held & set(ss)]
            grew = bool(more)
            for w in more:
                held |= set(left.pop(w))
                group.append(w)
        out.append(sorted(group))
    return sorted(out)


#: corners this near, as a share of the part, are one corner the kernel wrote twice (each face on its own)
SAME_SHARE = 1e-9


def _one_corner(drawn: np.ndarray) -> np.ndarray:
    """The triangles with corners that differ by rounding alone made one: the weld joins corners on an open rim only, and
    where parts share faces a third face hides that rim."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    at, back = np.unique(drawn.reshape(-1, 3), axis=0, return_inverse=True)
    near = cKDTree(at).query_pairs(SAME_SHARE * float(np.linalg.norm(np.ptp(at, axis=0))), output_type="ndarray")
    n = len(at)
    _k, group = connected_components(coo_matrix((np.ones(len(near)), (near[:, 0], near[:, 1])), shape=(n, n)),
                                     directed=False)
    first = np.full(int(group.max()) + 1, n, dtype=np.int64)
    np.minimum.at(first, group, np.arange(n))
    return at[first[group]][np.asarray(back).ravel()].reshape(-1, 3, 3)


def _wrapped(xyz: np.ndarray, tri: np.ndarray, own: np.ndarray, size: float, said: list[str], why: str,
             how: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The last of the last: a part whose triangles close no other way, wrapped from outside; measured and said."""
    try:
        p, t, f, words = REMESH.wrapped(xyz, _outward_open(tri), own, size, sizes=how["sizes"], distance=how["off"])
    except ValueError as exc:
        raise ValueError(f"{why}; {exc}" if why else str(exc)) from exc
    said.append(f"{why}: {words}" if why else words)
    return p, t, f


def _group(faces: dict[int, tuple[np.ndarray, np.ndarray]], volumes: dict[int, list[int]], size: float, said: list[str],
           how: dict[str, Any], way: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points, triangles, the face of each) of volumes that share faces, meshed again as one surface."""
    from scipy.spatial import cKDTree

    from meshpipeline.cad.triangle_solid import mend_holes, open_facts, places_said, weld

    mine = [s for s in dict.fromkeys(s for ss in volumes.values() for s in ss) if s in faces]
    if not mine:
        raise ValueError("the CAD kernel made no triangles of a part")
    drawn = _one_corner(np.concatenate([faces[s][0][faces[s][1]] for s in mine]))
    own = np.concatenate([np.full(len(faces[s][1]), s, dtype=np.int64) for s in mine])
    xyz, tri = weld(drawn)
    if len(tri) != len(drawn):                       # (flat ones left out by the weld: known again by their middles)
        own = own[cKDTree(drawn.mean(axis=1)).query(xyz[tri].mean(axis=1))[1]]
    for v, ss in volumes.items():
        part = _outward_open(tri[np.isin(own, ss)])
        if _tight(part):
            continue
        # (a face the kernel could not triangulate either leaves its rim open: filled, as a hole in a triangle file is)
        got = mend_holes(xyz, part, diag=float(np.linalg.norm(np.ptp(xyz, axis=0))))
        if got is None or not _tight(got[1]):
            if len(volumes) == 1 and way in ("", "wrapped"):
                return _wrapped(xyz, tri, own, size, said, f"part {v}'s faces do not close", how)
            raise ValueError(f"the CAD kernel's triangles of part {v} do not close")
        said.append(f"part {v}'s faces leave its surface open, and that was filled: {places_said(open_facts(xyz, part, to_mm=1.0))}")
        xyz, new = got[0], got[1][len(part):]
        bare = [s for s in ss if s not in faces] or ss[:1]
        tri = np.vstack([tri, new])
        own = np.concatenate([own, np.full(len(new), bare[0], dtype=np.int64)])
    (_v, _ss), *more = volumes.items()
    if way == "wrapped":
        if more:
            raise ValueError("parts that share faces cannot be wrapped: the skin between them would be lost")
        return _wrapped(xyz, tri, own, size, said, "", how)
    if way == "as_drawn" and more:
        bad = [w for v, ss in volumes.items()
               if (w := _wrong(xyz, tri[np.isin(own, ss)], REMESH.volume(xyz, _outward(xyz, tri[np.isin(own, ss)])),
                               REMESH._box(xyz, tri[np.isin(own, ss)])))]
        if bad:
            raise ValueError(bad[0])
        return xyz, tri, own
    if not more and REMESH.closed(tri):
        try:
            *got, words = REMESH.remesh(xyz, _outward(xyz, tri), own, size, drawn=False, raw=way == "as_drawn", **how)
            return tuple(got)
        except ValueError as exc:
            if way:
                raise
            return _wrapped(xyz, tri, own, size, said, f"part {_v}: {exc}", how)
    try:
        return _together(xyz, tri, own, volumes, size, how)
    except ValueError as exc:
        if more or way:
            raise
        return _wrapped(xyz, tri, own, size, said, f"part {_v}: {exc}", how)


def _tight(tri: np.ndarray) -> bool:
    """Whether a surface bounds a volume: every edge between two triangles, or four where the part touches itself along
    a line (a hinge's fold, a channel's lip) - the volume mesher takes that, only a missing side it does not."""
    e = np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    return len(tri) > 0 and bool((np.unique(e, axis=0, return_counts=True)[1] % 2 == 0).all())


def _wrong(p: np.ndarray, t: np.ndarray, was: float, box: np.ndarray) -> str:
    """Why a part's surface cannot be filled, empty when it can."""
    if not _tight(t):
        return "it does not close"
    n = REMESH.crossings(p, t)
    if n:
        return f"it crosses itself at {n} place(s)"
    got = REMESH.volume(p, _outward(p, t))
    if abs(got - was) > REMESH.VOLUME_SHARE * abs(was):
        return f"its volume moved by {100 * (got / was - 1):+.1f}%"
    far = float(np.abs(REMESH._box(p, t) - box).max())
    return f"its outermost points moved by {far:.3g} mm" if far > REMESH.BOX_SHARE * float(
        np.linalg.norm(np.ptp(p[np.unique(t)], axis=0))) else ""


def _outward_open(tri: np.ndarray) -> np.ndarray:
    """The triangles of a surface, open or closed, wound one way."""
    from meshpipeline.cad.ingest.surface import _consistent_flips

    turned = np.asarray(_consistent_flips(tri)).astype(bool)
    t = tri.copy()
    t[turned] = t[turned][:, [0, 2, 1]]
    return t


def _outward(xyz: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """The triangles of a closed surface wound one way, outward."""
    t = _outward_open(tri)
    return t if REMESH.volume(xyz, t) > 0 else t[:, [0, 2, 1]]


def _together(xyz: np.ndarray, tri: np.ndarray, own: np.ndarray, volumes: dict[int, list[int]], size: float,
              how: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Parts that share faces, in one go: the remesher keeps the lines where more than two faces meet. Each part is
    checked on its own; a crossing is not mended here (the mend knows one closed skin), its faces are held closer."""
    ppc = how["points_per_circle"]
    detail = DETAIL.Detail(xyz, tri, own, how["sizes"], points_per_circle=ppc)
    x, u, g, of, _whole = REMESH._cut_fine(xyz, tri, own, how["sizes"], size)
    if len(u) > len(tri):
        detail = DETAIL.Detail(x, u, g, how["sizes"], points_per_circle=ppc, whole=(detail, of))
    was = {v: _outward(x, u[np.isin(g, ss)]) for v, ss in volumes.items()}
    held = {v: (REMESH.volume(x, t), REMESH._box(x, t)) for v, t in was.items()}

    def judge(p: np.ndarray, t: np.ndarray, f: np.ndarray, *_: Any) -> REMESH.Judged:
        bad, n, at = [], 0, {}
        for v, ss in volumes.items():
            mine = np.isin(f, ss)
            said = _wrong(p, t[mine], *held[v])
            if said:
                bad.append(f"part {v}: {said}")
                pairs = REMESH.FILL.crossing_pairs(p, t[mine])
                n += max(1, len(pairs))
                met = np.unique(f[mine][np.unique(pairs)]).tolist()
                at.update(dict.fromkeys(met or sorted(set(ss) & set(np.unique(g).tolist())), bool(met)))
        if not bad:
            gone = DETAIL.lost(x, u, detail, p, t)
            if not len(gone):
                return (p, t, f), "", 0.0, {}
            bad, n, at = [f"{len(gone)} of the CAD's triangles were lost"], len(gone), dict.fromkeys(np.unique(g[gone]).tolist(), False)
        return None, "; ".join(bad[:2]), float(n), at
    return REMESH.tries(x, u, g, size, detail, judge, off=how["off"], fold=how["fold"])
