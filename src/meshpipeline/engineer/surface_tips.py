# Responsibility: a sharp tip the surface mesher left out, or made flat, is meshed again: rings of points on the CAD from
#   the last sound ring of the mesh to the tip's own point.
# Boundaries: runs inside a gmsh child, on the linear surface mesh, before the volume. It changes only the triangles of the
#   faces that meet at the tip, and never the CAD. A tip it cannot make is left exactly as it was, and is reported.
# Collaborates with: engineer/surface_cross (the caller, which finds what crosses and says what is left).
"""Why (mesh hunt, 22 Dec): near its point a cone or a needle is thinner than any one size, so gmsh puts one or two points
round it. Triangles between points of one line have no width: gmsh drops them without a word, and those between two are
flat. The volume mesh then closed under the tip and every check passed: a cone 100 mm long and 5 mm in radius lost its
last 11 mm, a thinner one a third of its length. A finer size does not end it, and gmsh cannot mesh finely where a face's
parametrization narrows to a point ("Identical points in triangulation"). Rings need neither."""
from __future__ import annotations

import json
from typing import Any

import numpy as np

#: how far apart two rings are, in edges of the ring before. They end, and the last one closes on the point, when what is
#: left is no longer than an edge of the mesh's own ring they start from: one element, whatever the tip's size or the part's
STEP = 3.0
#: the fewest points a ring may have, and the most rings
RING_MIN, RINGS_MAX = 5, 600
#: the most distances from the tip a first ring is looked for at
LEVELS_MAX = 300
#: a ring turns round the tip's axis by no more than this from one point to the next
TURN_MAX = float(np.radians(150.0))


class _Skin:
    """The surface mesh by gmsh's own tags: points, and the triangles of the faces that bound a volume."""

    def __init__(self, gmsh) -> None:
        tags, xyz, _u = gmsh.model.mesh.getNodes()
        self.X = np.zeros((int(max(tags, default=0)) + 1, 3))
        self.X[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
        tri, own, el = [], [], []
        for _d, s in gmsh.model.getEntities(2):
            if not len(gmsh.model.getAdjacencies(2, s)[0]):
                continue
            els, nodes = gmsh.model.mesh.getElementsByType(2, s)
            tri.append(np.asarray(nodes, dtype=np.int64).reshape(-1, 3))
            own.append(np.full(len(els), s, dtype=np.int64))
            el.append(np.asarray(els, dtype=np.int64))
        self.T = np.vstack(tri) if tri else np.zeros((0, 3), dtype=np.int64)
        self.own = np.concatenate(own) if own else np.zeros(0, dtype=np.int64)
        self.el = np.concatenate(el) if el else np.zeros(0, dtype=np.int64)
        _k, which, n = np.unique(np.sort(self.T, axis=1), axis=0, return_inverse=True, return_counts=True)
        self.twin = n[np.asarray(which).ravel()] > 1 if len(self.T) else np.zeros(0, dtype=bool)


def lost_tips(gmsh, skin: _Skin | None = None) -> list[dict[str, Any]]:
    """The CAD points of the solids no sound triangle reaches: {"point", "node", "at", "faces" that meet there, "long" how
    far it is to the nearest sound triangle}. A part read from triangles has no CAD to make one on."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    if from_triangles(gmsh):
        return []
    skin = skin or _Skin(gmsh)
    if not len(skin.T):
        return []
    held = np.zeros(len(skin.X), dtype=bool)
    held[skin.T[~skin.twin].ravel()] = True
    out = []
    for _d, p in gmsh.model.getEntities(0):
        node = gmsh.model.mesh.getNodes(0, p)[0]
        if not len(node) or held[int(node[0])]:
            continue
        faces = sorted({int(s) for c in gmsh.model.getAdjacencies(0, p)[0]
                        for s in gmsh.model.getAdjacencies(1, int(c))[0]})
        mine = np.isin(skin.own, faces) & ~skin.twin
        if not faces or not mine.any():
            continue
        at = skin.X[int(node[0])].copy()
        near = float(np.linalg.norm(skin.X[np.unique(skin.T[mine])] - at, axis=1).min())
        out.append({"point": p, "node": int(node[0]), "at": at, "faces": faces, "long": near})
    return out


#: on the model: the tips its surface mesh does not reach
LOST = "meshpipeline.lost_tips"


def measure(gmsh) -> None:
    """The tips this surface mesh does not reach, kept on the model (a volume, curving and splitting leave them as they
    are). Never fatal: it is a fact about the mesh, not a step of it."""
    try:
        rows = [{"at_mm": [round(float(x), 4) for x in t["at"]], "faces": [f"F{f}" for f in t["faces"]],
                 "mm": float(f"{t['long']:.3g}")} for t in lost_tips(gmsh)]
    except Exception as exc:  # noqa: BLE001 - said in the log
        print(f"surface_tips: not measured ({type(exc).__name__}: {exc})")
        rows = []
    gmsh.model.setAttribute(LOST, [json.dumps(r) for r in rows])


def measured(gmsh) -> list[dict[str, Any]]:
    """What `measure` found on this model: {"at_mm", "faces" that meet there, "mm" how far the mesh ends before it}."""
    if LOST not in gmsh.model.getAttributeNames():
        return []
    return [json.loads(r) for r in gmsh.model.getAttribute(LOST)]


def words(rows: list[dict[str, Any]]) -> str:
    """The fact, for the build's notes."""
    one = "; ".join(f"{r['mm']:g} mm at {r['at_mm']} on {', '.join(r['faces'])}" for r in rows[:6])
    return (f"{len(rows)} sharp tip{'s' if len(rows) != 1 else ''} of the part {'are' if len(rows) != 1 else 'is'} not in the "
            f"mesh, which ends before {'them' if len(rows) != 1 else 'it'}: {one}" + ("; ..." if len(rows) > 6 else ""))


def make_tips(gmsh) -> int:
    """Every lost tip meshed again on the CAD; how many were."""
    n = 0
    for tip in lost_tips(gmsh):
        try:
            why = _make(gmsh, tip)
        except Exception as exc:  # noqa: BLE001 - never fatal: this tip is left as it was, and said
            why = str(exc)
        n += not why
        print(f"surface_tips: {tip['long']:.4g} mm lost at point {tip['point']} {np.round(tip['at'], 3).tolist()}: "
              + (why or "meshed again"))
    return n


def _make(gmsh, tip: dict[str, Any]) -> str:
    """One tip; the reason it could not be made, or "". The mesh is changed only when every ring is sound."""
    skin = _Skin(gmsh)
    P, X = tip["at"], skin.X
    # the CAD curves that end at the tip: the ring crosses each at one point, and between two of them lies one face
    on = {}
    for c in (int(c) for c in gmsh.model.getAdjacencies(0, tip["point"])[0]):
        if not set(gmsh.model.getAdjacencies(1, c)[0].tolist()) & set(tip["faces"]) \
                or len(set(gmsh.model.mesh.getElementsByType(1, c)[1].tolist())) < 2:
            continue                            # (a line of no face of the solid; a cone's pole, a curve of no length)
        on[c] = set(np.asarray(gmsh.model.mesh.getNodes(1, c, True)[0], dtype=np.int64).tolist())
    found = _ring(skin, tip, list(on.values()))
    if found is None:
        return "no sound ring of the mesh goes round it"
    ring, gone = found
    curves = {next(i for i, v in enumerate(ring) if v in nodes): c for c, nodes in on.items()}
    edge: dict[tuple[int, int], int] = {}
    for t, s in zip(skin.T[gone].tolist(), skin.own[gone].tolist(), strict=True):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edge[a, b] = s
    n = len(ring)
    if (ring[0], ring[1]) not in edge:          # (walked the way the triangles taken out are wound)
        ring, curves = ring[::-1], {n - 1 - i: c for i, c in curves.items()}
    face = [edge.get((ring[i], ring[(i + 1) % n]), 0) for i in range(n)]            # (0: on none of them)
    if not all(face) or any(face[i] != face[i - 1] and i not in curves for i in range(n)):
        return "the ring's faces do not follow one another"

    out = X[ring]
    rings: list[tuple[np.ndarray, list[Any]]] = []
    now, share = out, 1.0
    last = float(np.linalg.norm(out - np.roll(out, -1, axis=0), axis=1).mean())
    reach = float(np.linalg.norm(out - P, axis=1).max())
    while True:
        wide = float(np.linalg.norm(now - np.roll(now, -1, axis=0), axis=1).mean())
        share -= STEP * wide / reach
        if share * reach <= last:
            break
        if len(rings) >= RINGS_MAX:
            return f"more than {RINGS_MAX} rings"
        want = P + share * (out - P)
        got, uv = np.empty_like(want), []
        for i in range(n):
            d, tag = (1, curves[i]) if i in curves else (2, face[i])
            p, u = gmsh.model.getClosestPoint(d, tag, want[i].tolist())
            got[i] = p
            uv.append(np.asarray(u, dtype=float).tolist())
        if not _goes_round(got, P):
            break                               # (the CAD itself is no longer round here: closed from the last sound ring)
        rings.append((got, uv))
        now = got

    new = int(gmsh.model.mesh.getMaxNodeTag()) + 1
    level = [list(ring)]
    nodes: dict[tuple[int, int], list[Any]] = {}
    for got, uv in rings:
        level.append(list(range(new, new + n)))
        for i in range(n):
            row = nodes.setdefault((1, curves[i]) if i in curves else (2, face[i]), [[], [], []])
            row[0].append(new + i)
            row[1].extend(got[i].tolist())
            row[2].extend(uv[i])
        new += n
    made: dict[int, list[int]] = {}
    for a, b in zip(level[:-1], level[1:], strict=True):
        for i in range(n):
            j = (i + 1) % n
            made.setdefault(face[i], []).extend([a[i], a[j], b[j], a[i], b[j], b[i]])
    for i in range(n):
        made.setdefault(face[i], []).extend([level[-1][i], level[-1][(i + 1) % n], tip["node"]])

    # (the curves' own segments between the ring and the tip follow the rings)
    lines = {}
    for i, c in curves.items():
        els, ends = gmsh.model.mesh.getElementsByType(1, c)
        cut = _beyond(np.asarray(ends, dtype=np.int64).reshape(-1, 2), ring[i], tip["node"])
        if cut is None:
            return f"curve {c} does not run from the ring to the tip"
        col = [row[i] for row in level] + [tip["node"]]
        lines[c] = (np.asarray(els)[cut], [v for pair in zip(col[:-1], col[1:], strict=True) for v in pair])
    for s in np.unique(skin.own[gone]).tolist():
        gmsh.model.mesh.removeElements(2, s, skin.el[gone & (skin.own == s)].tolist())
    for c, (els, _ends) in lines.items():
        gmsh.model.mesh.removeElements(1, c, els.tolist())
    for (d, tag), (tags, xyz, uv) in nodes.items():
        gmsh.model.mesh.addNodes(d, tag, tags, xyz, uv)
    for c, (_els, ends) in lines.items():
        gmsh.model.mesh.addElementsByType(c, 1, [], ends)
    for s, t in made.items():
        gmsh.model.mesh.addElementsByType(s, 2, [], t)
    return ""


def _ring(skin: _Skin, tip: dict[str, Any], curves: list[set[int]]) -> tuple[list[int], np.ndarray] | None:
    """The nearest closed ring of mesh edges round the tip, on its own faces, with a sound skin past it, that crosses each
    of the `curves` (their nodes) once: (its nodes in order, the triangles on the tip's side). One with no flat triangle past it is taken before any other."""
    mine = np.isin(skin.own, tip["faces"])
    T = skin.T[mine]
    off = np.linalg.norm(skin.X[T] - tip["at"], axis=2).min(axis=1)
    e = np.sort(np.vstack([skin.T[:, [0, 1]], skin.T[:, [1, 2]], skin.T[:, [2, 0]]]), axis=1)
    _u, eid, uses = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    eid = np.asarray(eid).ravel().reshape(3, -1)[:, mine]
    twin = off[skin.twin[mine]].max() if skin.twin[mine].any() else 0.0
    levels = np.unique(off)
    if len(levels) > LEVELS_MAX:                # (the near ones all, the far ones thinned)
        levels = levels[np.unique(np.geomspace(1, len(levels), LEVELS_MAX).astype(int) - 1)]
    for far in [d for d in levels if d >= twin] + [d for d in levels if d < twin]:
        inside = off <= far
        seen = np.bincount(eid[:, inside].ravel(), minlength=len(uses))
        rim = np.flatnonzero((seen > 0) & (seen < uses))
        if len(rim) < RING_MIN or (seen[rim] != 1).any() or (uses[rim] != 2).any():
            continue
        ring = _loop(_u[rim])
        if ring and all(len(c.intersection(ring)) == 1 for c in curves) and _goes_round(skin.X[ring], tip["at"]):
            gone = np.zeros(len(skin.T), dtype=bool)
            gone[np.flatnonzero(mine)[inside]] = True
            return ring, gone
    return None


def _loop(edges: np.ndarray) -> list[int] | None:
    """The one closed loop these edges make, as its nodes in order; None when they make anything else."""
    next_: dict[int, list[int]] = {}
    for a, b in edges.tolist():
        next_.setdefault(a, []).append(b)
        next_.setdefault(b, []).append(a)
    if any(len(v) != 2 for v in next_.values()):
        return None
    start = int(edges[0, 0])
    out, was, now = [start], start, next_[start][0]
    while now != start:
        out.append(now)
        a, b = next_[now]
        was, now = now, b if a == was else a
    return out if len(out) == len(edges) else None


def _goes_round(R: np.ndarray, tip: np.ndarray) -> bool:
    """Whether the ring goes once round the line from its middle to the tip, always turning the same way: the rings
    between it and the tip then cannot cross."""
    mid = R.mean(axis=0)
    axis = tip - mid
    long = float(np.linalg.norm(axis))
    if long <= 0:
        return False
    axis = axis / long
    side = np.cross(axis, [1.0, 0.0, 0.0] if abs(axis[0]) < 0.9 else [0.0, 1.0, 0.0])
    side /= np.linalg.norm(side)
    V = R - mid
    a = np.arctan2(V @ np.cross(axis, side), V @ side)
    turn = (np.roll(a, -1) - a + np.pi) % (2 * np.pi) - np.pi
    return bool((np.sign(turn) == np.sign(turn[0])).all() and (np.abs(turn) < TURN_MAX).all()
                and (np.abs(turn) > 1e-6).all() and abs(abs(turn.sum()) - 2 * np.pi) < 1e-6
                and (V @ axis < long).all())


def _beyond(segments: np.ndarray, start: int, end: int) -> list[int] | None:
    """The segments of a curve between two of its nodes."""
    of: dict[int, list[int]] = {}
    for i, (a, b) in enumerate(segments.tolist()):
        of.setdefault(a, []).append(i)
        of.setdefault(b, []).append(i)
    if start == end or end not in of or len(of[end]) != 1:
        return None
    out, now = [], end
    while now != start:
        step = [i for i in of[now] if i not in out]
        if len(step) != 1:
            return None
        out.append(step[0])
        a, b = segments[step[0]].tolist()
        now = b if a == now else a
    return out
