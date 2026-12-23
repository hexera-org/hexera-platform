# Responsibility: Hexahedra made by splitting tetrahedra that are never inverted: gmsh splits them as it always did
#                 (its new nodes on the curved CAD), and the new nodes of any hexahedron that comes out folded or
#                 under the product's shape floor move toward their straight places, worked out from the split itself,
#                 only as far as needed.
# Boundaries: runs inside the gmsh FEA route's child on the live gmsh model, after the tetrahedra are made; it moves
#             nodes and never adds or removes an element. When it fails it says every place (engineer/spot.Stopped) and
#             nothing else is tried: another way to split (BY) is Opus's to ask for.
# Collaborates with: engineer/split_spot.py (the step, with the fill kept and Opus's fixes on it).
"""WHY gmsh's own split inverts hexahedra (19 Dec, the 2 mm bracket: 4 inverted, worst scaled Jacobian -44).

Splitting a straight tetrahedron into four hexahedra (its corners, edge middles, face centres and centre) is an affine
image of the split of a regular one, so it is always valid. gmsh places the new nodes on the curved tetrahedron
instead - on a curved face, at the middle of their parents IN THE FACE'S PARAMETERS - which follows the CAD and gives
better shapes everywhere but one place: across the seam of a periodic face (a hole's cylinder) that middle is on the
far side of the hole, and the hexahedra round it fold. It also numbers a few hexahedra inside out (the flange: every
corner turned the wrong way on a well-shaped element); those are renumbered first.

So gmsh's split stands, and only where a hexahedron comes out under the floor do its new nodes move toward straight, a
quarter of the way at a time. The straight place of each new node is read from the split's own hexahedra (their edges
join corner - edge middle - face centre - centre): an edge middle between the two corners it joins, a face centre at
the mean of the edge middles it joins, a centre at the mean of the face centres; a corner refine() moved goes back to
where it was on the tetrahedra. Rounds go on while a hexahedron is
under the floor: no node moves past straight, and a hexahedron with every node straight is valid, so they end with
every element valid. Then each moved node on a curve or face goes back onto the CAD (its nearest point) as far as its
hexahedra allow - the largest of a full, three-quarter, half or quarter step that keeps them valid and at the floor
- so the mesh leaves the curve only where it must, and the build says by how much. Inside-out hexahedra are
renumbered by our own code (any gmsh). A tetrahedron with no volume of its own has no valid split: a hexahedron still folded at
the end is a failure, told with its place."""
from __future__ import annotations

from typing import Any

import numpy as np

from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engineer.spot import Stopped

#: gmsh's linear tetrahedron and hexahedron
TET4, HEX8 = 4, 5
#: a stop of the split (engineer/spot.Stopped.kind)
KIND = "split"
#: other ways to split, each only when Opus asks for it: every new node on the straight edges and faces of its tetrahedron;
#: gmsh's own split, its new nodes on the CAD and none moved. The same checks hold for all
STRAIGHT, GMSH = "straight", "gmsh"
BY = (STRAIGHT, GMSH)
#: steps from gmsh's place to straight: a node of a hexahedron under the floor moves one step a round, so it goes only
#: as far as its hexahedra need
STEPS = 4
#: each corner of gmsh's hexahedron and its three neighbours, in the order that gives a positive Jacobian
HEX_CORNER = ((0, 1, 3, 4), (1, 2, 0, 5), (2, 3, 1, 6), (3, 0, 2, 7), (4, 7, 5, 0), (5, 4, 6, 1), (6, 5, 7, 2),
              (7, 6, 4, 3))
#: gmsh's hexahedra: linear, 20-node, 27-node
HEX_TYPES = (5, 17, 12)
#: a hexahedron's corners numbered the other way round (the same shape, every corner turned over)
HEX_MIRROR = (0, 3, 2, 1, 4, 7, 6, 5)
#: the corners each edge node (8-19) and face node (20-25) of gmsh's 20/27-node hexahedron sits between; 26 is the centre
HEX_EDGE_NODES = ((0, 1), (0, 3), (0, 4), (1, 2), (1, 5), (2, 3), (2, 6), (3, 7), (4, 5), (4, 7), (5, 6), (6, 7))
HEX_FACE_NODES = ((0, 1, 2, 3), (0, 1, 5, 4), (0, 3, 7, 4), (1, 2, 6, 5), (2, 3, 7, 6), (4, 5, 6, 7))
#: fractions of the way back onto the CAD tried for a moved boundary node, largest first: the largest its hexahedra take
ONTO_CAD = (1.0, 0.75, 0.5, 0.25)
#: sweeps of putting moved boundary nodes back onto the CAD: a node held off by a neighbour can go once the neighbour
#: has moved; they stop early when a sweep moves nothing
SWEEPS = 3
#: the twelve edges of gmsh's hexahedron (its node order)
HEX_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))


def _hex_quality(gmsh) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(element tags, their 8 nodes, minimum scaled Jacobian) of every linear hexahedron."""
    tags, nodes = gmsh.model.mesh.getElementsByType(HEX8)
    if not len(tags):
        return np.zeros(0, dtype=np.int64), np.zeros((0, 8), dtype=np.int64), np.zeros(0)
    q = np.asarray(gmsh.model.mesh.getElementQualities(list(tags), "minSJ"))
    return np.asarray(tags, dtype=np.int64), np.asarray(nodes, dtype=np.int64).reshape(-1, 8), q


def corner_jacobians(xyz: np.ndarray) -> np.ndarray:
    """The scaled Jacobian at each of the 8 corners of each hexahedron (n, 8, 3) -> (n, 8)."""
    out = np.empty(xyz.shape[:2])
    for k, (c, a, b, d) in enumerate(HEX_CORNER):
        e1, e2, e3 = xyz[:, a] - xyz[:, c], xyz[:, b] - xyz[:, c], xyz[:, d] - xyz[:, c]
        n = np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1) * np.linalg.norm(e3, axis=1)
        out[:, k] = np.einsum("ij,ij->i", e1, np.cross(e2, e3)) / np.where(n > 0, n, 1.0)
    return out


def mirror_order(nodes: int) -> list[int]:
    """The node order that numbers a gmsh hexahedron of `nodes` nodes (8, 20 or 27) the other way round."""
    out = list(HEX_MIRROR)
    if nodes >= 20:
        index = {frozenset(e): 8 + k for k, e in enumerate(HEX_EDGE_NODES)}
        out += [index[frozenset((HEX_MIRROR[a], HEX_MIRROR[b]))] for a, b in HEX_EDGE_NODES]
    if nodes == 27:
        index = {frozenset(f): 20 + k for k, f in enumerate(HEX_FACE_NODES)}
        out += [index[frozenset(HEX_MIRROR[i] for i in f)] for f in HEX_FACE_NODES] + [26]
    return out


def renumber(gmsh, flip: set[int]) -> int:
    """Number the hexahedra `flip` (element tags) the other way round, any gmsh: each volume holding one is cleared and
    its nodes and elements put back, those hexahedra in mirror order. Returns how many were renumbered."""
    done = 0
    for _d, ent in gmsh.model.getEntities(3):
        types, etags, enodes = gmsh.model.mesh.getElements(3, ent)
        hit = [np.isin(np.asarray(et, dtype=np.int64), np.fromiter(flip, dtype=np.int64)) for et in etags]
        if not any(h.any() for h in hit):
            continue
        out = []
        for ty, h, en in zip(types, hit, enodes):
            n = int(gmsh.model.mesh.getElementProperties(int(ty))[3])
            en = np.asarray(en, dtype=np.int64).reshape(-1, n)
            if int(ty) in HEX_TYPES and h.any():
                en[h] = en[h][:, mirror_order(n)]
                done += int(h.sum())
            out.append(en.ravel().tolist())
        ntags, ncoord, npar = gmsh.model.mesh.getNodes(3, ent, includeBoundary=False)
        gmsh.model.mesh.clear([(3, ent)])
        gmsh.model.mesh.addNodes(3, ent, list(ntags), list(ncoord), list(npar))
        gmsh.model.mesh.addElements(3, ent, list(types), [list(et) for et in etags], out)
    return done


def _turn_inside_out(gmsh, tags: np.ndarray, conn: np.ndarray, flat: dict[int, np.ndarray],
                     pos: dict[int, np.ndarray]) -> int:
    """Renumber the hexahedra gmsh's split numbered inside out (19 Dec, the flange: the exact split of a valid
    tetrahedron read as inverted, -3.14, because every corner turns the wrong way). Read on the straight places,
    where a hexahedron of a valid tetrahedron has all eight corners one way: all turned over is the numbering, never
    the shape. Returns how many were renumbered."""
    X = np.array([[flat.get(int(n), pos[int(n)]) for n in row] for row in conn])
    flip = np.nonzero((corner_jacobians(X) < 0).all(axis=1))[0] if len(X) else np.zeros(0, dtype=np.int64)
    return renumber(gmsh, {int(t) for t in tags[flip]}) if len(flip) else 0


def _onto_cad(gmsh, nodes: list[int], cur: dict[int, np.ndarray], etags: np.ndarray, conn: np.ndarray,
              floor: float) -> dict[str, Any]:
    """Put the moved nodes on curves and faces back onto the CAD as far as their hexahedra allow: to the CAD point
    nearest each, the largest of ONTO_CAD's steps that keeps every hexahedron round it valid and at or above the
    floor (or no worse than it was, where it was under). Returns the most any of them is off the CAD before and after
    (mm) and how many went fully back."""
    at: dict[int, list[int]] = {}
    for k, row in enumerate(conn.tolist()):
        for n in row:
            at.setdefault(n, []).append(k)
    where: dict[int, tuple[int, int]] = {}
    for n in nodes:
        _c, _p, dim, ent = gmsh.model.mesh.getNode(n)
        if dim in (1, 2):
            where[n] = (int(dim), int(ent))

    def gap(n: int) -> tuple[float, np.ndarray, list[float]]:
        try:
            on, par = gmsh.model.getClosestPoint(*where[n], cur[n].tolist())
        except Exception as exc:
            raise _no_place_on_cad(gmsh, {n: where[n]}, cur, exc) from exc
        on = np.asarray(on, float)
        return float(np.linalg.norm(on - cur[n])), on, list(par)

    def shape(ks: list[int]) -> float:
        """The worst shape of hexahedra `ks`: the lower of gmsh's minSJ and the scaled Jacobian at their corners
        (what the delivered mesh's measure reads), so no step puts one under the floor by either."""
        if not ks:
            return 1.0
        rows = conn[ks]
        X = np.array([[gmsh.model.mesh.getNode(int(n))[0] for n in row] for row in rows], float)
        return min(float(min(gmsh.model.mesh.getElementQualities(etags[ks].tolist(), "minSJ"))),
                   float(corner_jacobians(X).min()))

    first, none, last_said = {}, {}, None
    for n in where:
        try:
            first[n] = gap(n)[0]
        except Stopped as stop:
            none[n], last_said = where[n], stop.__cause__
    if none:                            # (every such node at once, before any is moved)
        raise _no_place_on_cad(gmsh, none, cur, last_said) from last_said
    for _s in range(SWEEPS):
        moved = 0
        for n in where:
            d, on, par = gap(n)
            if d <= 1e-9 * (1.0 + float(np.abs(on).max())):
                continue
            hexes = at.get(n, [])
            bar = min(floor, shape(hexes))
            p0 = cur[n]
            for f in ONTO_CAD:
                p = p0 + f * (on - p0)
                gmsh.model.mesh.setNode(n, p.tolist(), par if f == 1.0 else [])
                if shape(hexes) >= max(bar, 1e-9):
                    cur[n] = p
                    moved += 1
                    break
            else:
                gmsh.model.mesh.setNode(n, p0.tolist(), [])
        if not moved:
            break
    last = {n: gap(n)[0] for n in where}
    return {"off_cad_mm_before": round(max(first.values(), default=0.0), 4),
            "off_cad_mm": round(max(last.values(), default=0.0), 4),
            "back_on_cad": sum(1 for n in where if last[n] <= 1e-6 < first[n])}


def _corners(tags: np.ndarray, xyz: np.ndarray, before: np.ndarray) -> dict[int, np.ndarray]:
    """The split's corner nodes, each with where it was on the tetrahedra. refine() numbers the nodes afresh and may
    move a corner on a curved face by a hair (0.12 mm on the flange, enough to fold a thin tetrahedron's hexahedra),
    so a corner is found by where it is: the nearest node, taken when it is under a quarter of the way to that
    corner's nearest other corner (a new node of the split sits at least half an edge from every corner)."""
    from scipy.spatial import cKDTree
    if len(before) < 2 or not len(xyz):
        return {}
    near, _i = cKDTree(before).query(before, k=2)
    d, i = cKDTree(xyz).query(before, k=1)
    ok = d < 0.25 * near[:, 1]
    return {int(tags[j]): before[k] for k, j in zip(np.nonzero(ok)[0], i[ok])}


def straight_places(conn: np.ndarray, old: dict[int, np.ndarray]) -> dict[int, np.ndarray]:
    """Where each node of the split would sit on the straight tetrahedra, from the hexahedra's edges: a corner where
    it was on the tetrahedra (`old`); an edge middle (a new node joined to a corner) between the corners it joins; a
    face centre (joined to edge middles but no corner) at the mean of those; a centre (the rest) at the mean of the
    face centres it joins."""
    pairs = np.concatenate([conn[:, [a, b]] for a, b in HEX_EDGES])
    pairs = np.unique(np.sort(pairs, axis=1), axis=0)
    nbrs: dict[int, set[int]] = {}
    for a, b in pairs.tolist():
        nbrs.setdefault(a, set()).add(b)
        nbrs.setdefault(b, set()).add(a)
    out: dict[int, np.ndarray] = {n: old[n] for n in nbrs if n in old}
    edge = {n for n in nbrs if n not in old and any(m in old for m in nbrs[n])}
    for n in edge:
        out[n] = np.mean([old[m] for m in nbrs[n] if m in old], axis=0)
    faces = {n for n in nbrs if n not in old and n not in out and any(m in edge for m in nbrs[n])}
    for n in faces:
        out[n] = np.mean([out[m] for m in nbrs[n] if m in edge], axis=0)
    for n in nbrs:
        if n not in old and n not in out:
            got = [out[m] for m in nbrs[n] if m in faces]
            if got:
                out[n] = np.mean(got, axis=0)
    return out


def _faces_of(gmsh, dim: int, tag: int) -> set[int]:
    """The CAD faces a face or an edge belongs to."""
    return {tag} if dim == 2 else {int(f) for f in gmsh.model.getAdjacencies(1, tag)[0]} if dim == 1 else set()


def _no_place_on_cad(gmsh, nodes: dict[int, tuple[int, int]], cur: dict[int, np.ndarray], exc: BaseException | None) -> Stopped:
    """The new nodes whose nearest point of the CAD gmsh cannot give, with the edges and faces they are on."""
    names = sorted({f"{'F' if d == 2 else 'E'}{t}" for d, t in nodes.values()})
    faces = sorted({f for d, t in nodes.values() for f in _faces_of(gmsh, d, t)})
    return Stopped(f"{len(nodes)} new node(s) of the split could not be put back onto {PLACES.words(names)}: "
                   f"gmsh gives no nearest point there ({exc})",
                   faces, sorted({int(v) for f in faces for v in gmsh.model.getAdjacencies(2, f)[0]}),
                   [cur[n].tolist() for n in nodes], kind=KIND, count=len(nodes))


def _named(gmsh, why: str) -> Stopped:
    """A failure of gmsh's own: the faces, parts and nodes it names, if any."""
    faces, parts, at = set(), set(), []
    try:
        for d, t in gmsh.model.mesh.getLastEntityError():
            faces |= _faces_of(gmsh, int(d), int(t))
            parts |= {int(t)} if d == 3 else set()
        at = [np.asarray(gmsh.model.mesh.getNode(int(n))[0], float).tolist() for n in gmsh.model.mesh.getLastNodeError()]
    except Exception:  # noqa: BLE001, S110 - it names none, or one that is gone: the reason is said without a place
        pass
    return Stopped(why, sorted(faces), sorted(parts), at, kind=KIND, count=max(1, len(at)))


def _tags(rows: list[dict[str, Any]], key: str) -> list[int]:
    """The faces or the parts of these places, by number."""
    return sorted({int(n[1:]) for r in rows for n in ([r[key]] if key == "part" else r.get(key) or [])})


def _where(gmsh, etags: np.ndarray, conn: np.ndarray, q: np.ndarray, what: str = "scaled_jacobian",
           fill: tuple[np.ndarray, np.ndarray] | None = None) -> list[dict[str, Any]]:
    """Where these elements are, the worst first: the middle of each (mm), `what` it measures, its part, the CAD faces it lies
    on and the tetrahedron: its own number, or with `fill` (the tetrahedra's numbers and middles before the split) the one a
    hexahedron was cut from."""
    rows, tree = [], None
    if fill is not None and len(fill[0]):
        from scipy.spatial import cKDTree
        tree = cKDTree(fill[1])
    for k in np.argsort(q):
        got = [gmsh.model.mesh.getNode(int(n)) for n in conn[k]]
        X = np.array([g[0] for g in got], float)
        faces = {f for g in got for f in _faces_of(gmsh, int(g[2]), int(g[3]))} & {int(g[3]) for g in got if g[2] == 2}
        part = int(gmsh.model.mesh.getElement(int(etags[k]))[3])
        row = {"at_mm": [round(float(v), 4) for v in X.mean(axis=0)], what: float(f"{float(q[k]):.4g}"), "part": f"P{part}",
               **({"faces": [f"F{f}" for f in sorted(faces)]} if faces else {})}
        if tree is not None and fill is not None:
            # (the split puts one of a hexahedron's corners at the middle of its tetrahedron: the nearest of the eight says which)
            d, i = tree.query(X)
            row["tetrahedron"] = int(fill[0][i[int(np.argmin(d))]])
        elif conn.shape[1] == 4:
            row["tetrahedron"] = int(etags[k])
        rows.append(row)
    return rows


def _folded(rows: list[dict[str, Any]], of: int, by: str = "") -> Stopped:
    """The hexahedra still folded, as a stop with every place."""
    n = len(rows)
    return Stopped(f"{n:,} of {of:,} hexahedra are folded after the split (scaled Jacobian {rows[0]['scaled_jacobian']:g} at worst): their "
                   "new nodes stand " + ("where gmsh put them" if by == GMSH else "as straight as the tetrahedra they were cut from allow"),
                   _tags(rows, "faces"), _tags(rows, "part"), [r["at_mm"] for r in rows], kind=KIND, count=n, places=rows)


def hexahedra(gmsh) -> str:
    """What a mesh Opus's script left holds, held to the split's own check: "" when no hexahedron is in it (it is still to be
    split); raises with the places when one is folded."""
    etags, conn, q = _hex_quality(gmsh)
    if not len(etags):
        return ""
    bad = q <= 0
    if bad.any():
        rows = _where(gmsh, etags[bad], conn[bad], q[bad])
        raise Stopped(f"{len(rows):,} of the script's {len(etags):,} hexahedra are folded (scaled Jacobian {rows[0]['scaled_jacobian']:g} at worst)",
                      _tags(rows, "faces"), _tags(rows, "part"), [r["at_mm"] for r in rows], kind=KIND, count=len(rows), places=rows)
    other = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1]) - len(etags)
    return f"{len(etags):,} hexahedra by the script, the worst scaled Jacobian {float(q.min()):.3g}" + (
        f", beside {other:,} elements of other kinds" if other else "")


def split(gmsh, floor: float, by: str = "") -> dict[str, Any]:
    """Split the tetrahedra of the live model into hexahedra (gmsh's split), every one valid and at or above `floor`
    (the product's shape floor, scaled Jacobian) where straight can reach it. Returns what was done: new nodes left
    where gmsh put them, new nodes moved toward straight and the most any moved (mm), hexahedra under the floor at the end, the
    worst shape and where it is. `by`: one of BY, another way to split. Raises engineer/spot.Stopped, with every place it knows, when it fails or a hexahedron stays
    folded; the mesh is then part way, and the caller has the tetrahedra."""
    try:
        return _split(gmsh, floor, by)
    except Stopped:
        raise
    except Exception as exc:
        raise _named(gmsh, f"the split of the tetrahedra into hexahedra stopped: {str(exc).strip() or type(exc).__name__}") from exc


def _split(gmsh, floor: float, by: str = "") -> dict[str, Any]:
    before_tags, before, _u = gmsh.model.mesh.getNodes()
    before = np.asarray(before, float).reshape(-1, 3)
    fill = _tetrahedra(gmsh, np.asarray(before_tags, dtype=np.int64), before)
    # refine() splits each tetrahedron in four; "linear" leaves its new nodes on the straight edges, off the CAD's curves
    want = {"Mesh.SubdivisionAlgorithm": 2, "Mesh.SecondOrderLinear": int(by == STRAIGHT)}
    was = {k: gmsh.option.getNumber(k) for k in want}
    for k, v in want.items():
        gmsh.option.setNumber(k, v)
    try:
        gmsh.model.mesh.refine()
    finally:
        for k, v in was.items():
            gmsh.option.setNumber(k, v)
    etags, conn, q = _hex_quality(gmsh)
    if not len(etags):
        raise RuntimeError("no hexahedron came of it")
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    tags = np.asarray(tags, dtype=np.int64)
    xyz = np.asarray(xyz, float).reshape(-1, 3)
    pos = dict(zip(tags.tolist(), xyz))
    old = _corners(tags, xyz, before)
    turned = 0
    new = len(tags) - len(old)          # the corners refine() moved count among the nodes moved, if they move
    step: dict[int, int] = {}
    cad: dict[str, Any] = {}
    if len(q) and (q < floor).any():
        # only hexahedra of the split's own pattern (one corner each) are read; a node of any other stays put
        one = np.isin(conn, np.fromiter(old, dtype=np.int64)).sum(axis=1) == 1
        flat = straight_places(conn[one], old)
        turned = _turn_inside_out(gmsh, etags[one], conn[one], flat, pos)
        if turned:
            etags, conn, q = _hex_quality(gmsh)
        flat = {n: p for n, p in flat.items() if np.any(p != pos[n])}        # a node already straight never moves
        # ends: each round moves a node one step, and no node moves past straight, where every hexahedron is valid
        while not by:
            back = {int(n) for n in conn[q < floor].ravel() if int(n) in flat and step.get(int(n), 0) < STEPS}
            if not back:
                break
            for n in back:
                step[n] = step.get(n, 0) + 1
                gmsh.model.mesh.setNode(n, (pos[n] + step[n] / STEPS * (flat[n] - pos[n])).tolist(), [])
            _t, conn, q = _hex_quality(gmsh)
        if step:
            cur = {n: pos[n] + step[n] / STEPS * (flat[n] - pos[n]) for n in step}
            etags, conn, q = _hex_quality(gmsh)
            cad = _onto_cad(gmsh, sorted(step), cur, etags, conn, floor)
            etags, conn, q = _hex_quality(gmsh)
    if (q <= 0).any():
        bad = q <= 0
        raise _folded(_where(gmsh, etags[bad], conn[bad], q[bad], fill=fill), len(q), by)
    if by == STRAIGHT:
        cad = _off_cad(gmsh, tags, old)
    worst = np.argmin(q)
    return {"as_gmsh_placed": new - sum(n not in old for n in step), "renumbered": turned, "moved": len(step),
            "off_cad_mm_before": cad.get("off_cad_mm_before", 0.0), "off_cad_mm": cad.get("off_cad_mm", 0.0),
            "back_on_cad": cad.get("back_on_cad", 0), "inverted": 0, "floor": floor,
            "under_floor": int((q < floor).sum()), "worst": round(float(q[worst]), 4),
            "worst_at": _where(gmsh, etags[[worst]], conn[[worst]], q[[worst]])[0], "of": len(q), "by": by,
            "not_measured": cad.get("not_measured", [])}


def _off_cad(gmsh, tags: np.ndarray, old: dict[int, np.ndarray]) -> dict[str, Any]:
    """How far the split's new nodes on edges and faces are from the CAD (mm), and the edges and faces gmsh gives no nearest
    point on."""
    far, none = 0.0, []
    for d, e in [x for k in (1, 2) for x in gmsh.model.getEntities(k)]:
        nt, nx, _u = gmsh.model.mesh.getNodes(d, e)
        new = np.array([int(n) not in old for n in nt], dtype=bool)
        X = np.asarray(nx, dtype=float).reshape(-1, 3)[new] if len(nt) else np.zeros((0, 3))
        if not len(X):
            continue
        try:
            on = np.asarray(gmsh.model.getClosestPoint(d, e, X.ravel().tolist())[0], dtype=float).reshape(-1, 3)
            far = max(far, float(np.linalg.norm(on - X, axis=1).max()))
        except Exception:  # noqa: BLE001 - told by its name: not measured there
            none.append(f"{'F' if d == 2 else 'E'}{e}")
    return {"off_cad_mm": round(far, 4), "not_measured": none}


def _tetrahedra(gmsh, tags: np.ndarray, xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The numbers and the middles of the tetrahedra to be split. One that is flat or inside out has no valid split (its
    hexahedra would only read as valid once they are renumbered): raises with every place, before anything is split."""
    els, nodes = gmsh.model.mesh.getElementsByType(TET4)
    if not len(els):
        return np.zeros(0, dtype=np.int64), np.zeros((0, 3))
    els, nodes = np.asarray(els, dtype=np.int64), np.asarray(nodes, dtype=np.int64).reshape(-1, 4)
    at = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    at[tags] = np.arange(len(tags))
    X = xyz[at[nodes]]
    six = np.einsum("ij,ij->i", np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), X[:, 3] - X[:, 0])
    bad = np.flatnonzero(six * (np.sign(np.median(six)) or 1.0) <= 0)
    if len(bad):
        rows = _where(gmsh, els[bad], nodes[bad], -np.abs(six[bad]) / 6.0, "volume_mm3")
        raise Stopped(f"{len(bad):,} of the {len(els):,} tetrahedra to be split are flat or inside out, so no split of them is valid",
                      _tags(rows, "faces"), _tags(rows, "part"), [r["at_mm"] for r in rows], kind=KIND, count=len(bad),
                      places=rows)
    return els, X.mean(axis=1)


def words(rec: dict[str, Any]) -> str:
    """The build's note on the split, "" when every new node stayed where gmsh put it and every shape is over the floor."""
    said = []
    if rec.get("by") == GMSH:
        said.append("gmsh's own split, its new nodes on the CAD where gmsh put them")
    elif rec.get("by") == STRAIGHT:
        none = rec.get("not_measured") or []
        said.append("every new node of the split is on the straight edges and faces of its tetrahedron: on the CAD's curves the boundary is "
                    f"up to {float(rec.get('off_cad_mm') or 0.0):.2g} mm off the CAD"
                    + (f", not measured on {PLACES.words(none)} "
                       "(gmsh gives no nearest point there)" if none else ""))
    if rec.get("moved"):
        off = float(rec.get("off_cad_mm") or 0.0)
        said.append(f"{rec['moved']:,} node(s) of the split were moved toward straight where placing them on the curved CAD "
                    "folded or spoiled their hexahedra, then put back onto the CAD as far as the hexahedra allow"
                    + (f": the boundary is up to {off:.2g} mm off the CAD there" if off > 0 else ": all of them are on it"))
    if rec.get("under_floor"):
        at = rec["worst_at"]
        said.append(f"{rec['under_floor']:,} of the {rec['of']:,} hexahedra of the split are under the shape limit {rec['floor']:g} (scaled "
                    f"Jacobian), the worst {rec['worst']:g} at ({', '.join(f'{v:g}' for v in at['at_mm'])}) mm in {at['part']}"
                    + (f" on {', '.join(at['faces'])}" if at.get("faces") else ""))
    return "; ".join(said)
