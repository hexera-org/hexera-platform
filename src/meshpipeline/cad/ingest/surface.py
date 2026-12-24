# Responsibility: Hold a triangle surface read from any mesh format, measure it, and write it as the canonical STL.
# Owns: the SurfaceMesh value, its cleaning (finite coordinates, no collapsed triangles), its measurements, and the canonical STL encodings.
# Boundaries: numpy over arrays; it reads no source format and decides nothing about meshing.
# Collaborates with: cad/ingest/readers.py (fills it), cad/ingest/canonical.py (writes it), cad/regions.py (what counts as a meaningful name).
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.cad.same_rows import unique_rows

#: The solid name triangles that belong to no named group are written under, when others are named.
UNNAMED_SOLID = "surface"
_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9_.\-]+")


class SurfaceError(ValueError):
    """A surface that cannot be meshed from: nothing in it, or coordinates that are not numbers."""


@dataclass
class SurfaceMesh:
    points: np.ndarray                     # (n, 3) float64, the file's own unit
    triangles: np.ndarray                  # (m, 3) int64 indices into points
    #: (m,) int, index into names; -1 = no named group. None on construction = all unnamed.
    group: Any = None
    names: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.points = np.asarray(self.points, dtype=np.float64).reshape(-1, 3)
        self.triangles = np.asarray(self.triangles, dtype=np.int64).reshape(-1, 3)
        if self.group is None:
            self.group = np.full(len(self.triangles), -1, dtype=np.int64)
        self.group = np.asarray(self.group, dtype=np.int64).reshape(-1)
        if len(self.group) != len(self.triangles):
            raise SurfaceError("internal: one group per triangle is required")

    @property
    def n_triangles(self) -> int:
        return int(len(self.triangles))

    def corners(self) -> np.ndarray:
        """(m, 3, 3) triangle corner coordinates."""
        return self.points[self.triangles]


def concat(parts: list[SurfaceMesh]) -> SurfaceMesh:
    """One surface from several, each part's group names kept (equal names merge into one group)."""
    names: list[str] = []
    pts: list[np.ndarray] = []
    tris: list[np.ndarray] = []
    groups: list[np.ndarray] = []
    notes: list[str] = []
    offset = 0
    for p in parts:
        remap = np.full(len(p.names) + 1, -1, dtype=np.int64)
        for i, n in enumerate(p.names):
            if n not in names:
                names.append(n)
            remap[i] = names.index(n)
        pts.append(p.points)
        tris.append(p.triangles + offset)
        groups.append(np.where(p.group >= 0, remap[np.clip(p.group, 0, None)], -1)
                      if len(p.names) else np.full(len(p.triangles), -1, dtype=np.int64))
        notes.extend(n for n in p.notes if n not in notes)
        offset += len(p.points)
    if not parts:
        return SurfaceMesh(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), names=[])
    return SurfaceMesh(np.vstack(pts), np.vstack(tris), np.concatenate(groups), names, notes)


def clean(mesh: SurfaceMesh) -> SurfaceMesh:
    """Refuse what cannot be meshed from, then the SAFE cleanup (`tidy`): nothing it does moves a
    point or changes the shape."""
    if mesh.n_triangles == 0 or len(mesh.points) == 0:
        raise SurfaceError("the file holds no surface triangles")
    if not np.isfinite(mesh.points).all():
        raise SurfaceError("the file has coordinates that are not numbers (NaN or infinity)")
    t = mesh.triangles
    if t.min() < 0 or t.max() >= len(mesh.points):
        raise SurfaceError("the file's faces point at vertices that do not exist")
    tidied, _report = tidy(mesh)
    return tidied


@dataclass(frozen=True)
class TidyReport:
    """What the safe cleanup changed. Every item leaves the shape exactly as it was."""

    merged_points: int = 0          # corners that sat on the same spot, made one vertex
    zero_area: int = 0              # triangles collapsed to a line or a point, left out
    duplicates: int = 0             # second copies of a triangle in the same group, left out
    turned: int = 0                 # triangles turned to face the same way as their neighbours
    #: zero-area triangles whose three corners lie on one line and which closed a seam (a corner sitting on the middle
    #: of the next triangle's side - a T-junction): the neighbour is split at that corner, so the seam stays closed
    split_at_seam: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.zero_area or self.duplicates or self.turned)

    def notes(self) -> list[str]:
        out = []
        if self.duplicates:
            out.append(f"{self.duplicates} doubled triangle(s) were left out: second copies of "
                       "a face, or zero-thickness slivers made of two copies")
        if self.zero_area:
            out.append(f"{self.zero_area} zero-area triangle(s) were left out")
        if self.split_at_seam:
            out.append(f"{self.split_at_seam} of them closed a seam where a corner sits on the middle of the next "
                       "triangle's side, so that triangle was split at the corner and the seam stays closed")
        if self.turned:
            out.append(f"{self.turned} triangle(s) were turned to face the same way as their "
                       "neighbours")
        return out


def tidy(mesh: SurfaceMesh) -> tuple[SurfaceMesh, TidyReport]:
    """The shape-preserving cleanup of a canonical surface, and what it changed.

    1. corners at exactly the same coordinates become one vertex (nothing moves);
    2. triangles collapsed to a line or a point are left out (they enclose nothing); one whose three corners lie on a
       line and which closed a seam (`_split_at_seams`) leaves its neighbour split at its middle corner, so the
       surface stays as closed as it was;
    3. a triangle written more than once within one group is resolved by what its edges say
       (`_doubled_to_drop`): a loose sliver goes, a face written twice keeps one copy, a wall two
       regions share keeps both; copies in different groups are never touched;
    4. triangles are turned so that every edge two of them share is walked in opposite
       directions - per connected piece, the way the majority already faces wins, so a file that
       was consistent is left exactly as it was.
    Nothing is filled, smoothed, cut or moved."""
    corners = mesh.points[mesh.triangles]
    pts, inv = unique_rows(corners.reshape(-1, 3), return_inverse=True)
    t = inv.reshape(-1, 3).astype(np.int64)
    merged = int(len(np.unique(mesh.triangles)) - len(pts))
    group = np.asarray(mesh.group, dtype=np.int64)

    c = pts[t]
    area2 = np.linalg.norm(np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]), axis=1)
    distinct = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    if not (distinct & (area2 > 0.0)).any():
        raise SurfaceError("every triangle in the file has zero area")
    collapsed = int((~distinct).sum())
    t, group, area2 = t[distinct], group[distinct], area2[distinct]
    # copies first (a file written whole three times over copies its zero-area triangles too), then the zero-area ones
    drop = _doubled_to_drop(t, group)
    if drop.any():
        # self-check: counting a triangle's copies once must not leave the surface more open or more over-used than
        # counting every copy did (the rule before 21 Dec)
        before = _doubled_to_drop(t, group, copies_once=False)
        if (before != drop).any() and sum(_edge_use(t[~drop])) > sum(_edge_use(t[~before])):
            drop = before
    duplicates = int(drop.sum())
    if duplicates:
        t, group, area2 = t[~drop], group[~drop], area2[~drop]
    keep = area2 > 0.0
    zero_area = collapsed + int((~keep).sum())
    t, group, split = _split_at_seams(pts, t, group, keep, ~keep)

    flip = _consistent_flips(t)
    turned = int(flip.sum())
    if turned:
        t = np.where(flip[:, None], t[:, ::-1], t)
    report = TidyReport(max(merged, 0), zero_area, duplicates, turned, split)
    notes = list(mesh.notes) + [n for n in report.notes() if n not in mesh.notes]
    return SurfaceMesh(pts, t, group, list(mesh.names), notes), report


def _edge_use(t: np.ndarray) -> tuple[int, int]:
    """(open edges: used by one triangle, over-used edges: by more than two)."""
    if not len(t):
        return 0, 0
    e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    _, counts = unique_rows(e, return_counts=True)
    return int((counts == 1).sum()), int((counts > 2).sum())


def _split_at_seams(pts: np.ndarray, t: np.ndarray, group: np.ndarray, keep: np.ndarray,
                    line: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """The triangles without the zero-area ones, where a zero-area triangle whose three distinct corners lie on one
    line (`line`; `keep` marks the triangles with area) closed a seam: a corner M sitting on the middle of side XY of the next triangle XYO (a T-junction,
    the way some CAD exporters close one). Leaving it out alone would open the seam X-M-Y (a real file, 21 Dec: two
    such triangles opened six edges, the opening was then filled as a 50 mm "hole" and the solid came out invalid).
    So XYO, the one other triangle on XY, is split at M into XMO and MYO: same plane, same area, same winding, and
    the seam stays closed. Self-check: the split is kept only when it leaves no more open edges and no more edges shared
    by three or more triangles than leaving the zero-area triangles out would; otherwise they are just left out, as before. Returns (triangles, groups, splits)."""
    plain_t, plain_g = t[keep], group[keep]
    if not line.any():
        return plain_t, plain_g, 0
    tris = [list(map(int, x)) for x in plain_t]
    grp = [int(g) for g in plain_g]
    users: dict[tuple[int, int], list[int]] = {}

    def link(i: int) -> None:
        a, b, d = tris[i]
        for x, y in ((a, b), (b, d), (d, a)):
            users.setdefault((min(x, y), max(x, y)), []).append(i)

    def unlink(i: int) -> None:
        a, b, d = tris[i]
        for x, y in ((a, b), (b, d), (d, a)):
            users[(min(x, y), max(x, y))].remove(i)

    # only the triangles on a zero-area triangle's long side can be split (and the halves, linked as they are made)
    n = len(pts)
    caps = t[line]
    cc = pts[caps]
    long_k = np.argmax(np.linalg.norm(cc[:, [1, 2, 0]] - cc, axis=2), axis=1)
    r = np.arange(len(caps))
    lx, ly = caps[r, long_k], caps[r, (long_k + 1) % 3]
    wanted = np.minimum(lx, ly) * n + np.maximum(lx, ly)
    e = np.stack([plain_t, np.roll(plain_t, -1, axis=1)], axis=2)
    ek = e.min(axis=2) * n + e.max(axis=2)
    for i in np.flatnonzero(np.isin(ek, wanted).any(axis=1)).tolist():
        link(i)
    todo = [list(map(int, x)) for x in caps]
    split = 0
    for _pass in range(len(todo)):
        left = []
        for cap in todo:
            side = [np.linalg.norm(pts[cap[(k + 1) % 3]] - pts[cap[k]]) for k in range(3)]
            k = int(np.argmax(side))
            x, y, m = cap[k], cap[(k + 1) % 3], cap[(k + 2) % 3]
            on = users.get((min(x, y), max(x, y)), [])
            u = float(np.dot(pts[m] - pts[x], pts[y] - pts[x]) / max(side[k] ** 2, 1e-300))
            if len(on) != 1 or not 0.0 < u < 1.0:
                left.append(cap)
                continue
            i = on[0]
            p, q, o = tris[i]
            while {p, q} != {x, y}:
                p, q, o = q, o, p
            if m == o:
                left.append(cap)
                continue
            unlink(i)
            tris[i] = [p, m, o]
            tris.append([m, q, o])
            grp.append(grp[i])
            link(i)
            link(len(tris) - 1)
            split += 1
        if len(left) == len(todo):
            break
        todo = left
    if not split:
        return plain_t, plain_g, 0
    out = np.asarray(tris, dtype=np.int64)
    (o1, v1), (o0, v0) = _edge_use(out), _edge_use(plain_t)
    if o1 > o0 or v1 > v0:
        return plain_t, plain_g, 0
    return out, np.asarray(grp, dtype=np.int64), split


def _doubled_to_drop(t: np.ndarray, group: np.ndarray, *, copies_once: bool = True) -> np.ndarray:
    """Which copies of a triangle written more than once (same corners, same group) to leave out.

    What a doubled triangle IS is read from its edges - how many OTHER triangles use each one (copies of one
    triangle counted once):
    - two edges used by nothing else: a zero-thickness sliver hanging off one edge (the Fluent
      aorta's defect). Every copy goes; one alone would flap loose.
    - every edge used by at most one other: a face written twice (or more). One copy stays.
    - an edge used by two or more others: a wall two pieces share (the interface of a
      multi-region file written without names). Every copy stays - the wall is real, and its two
      sides are what tells the regions apart.
    """
    m = len(t)
    drop = np.zeros(m, dtype=bool)
    key = np.c_[np.sort(t, axis=1), group]
    _, first, set_ids, copies = unique_rows(key, return_index=True, return_inverse=True, return_counts=True)
    k = copies[set_ids]
    if not (k > 1).any():
        return drop
    e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    _, einv = unique_rows(e, return_inverse=True)
    edge_of = einv.reshape(3, -1).T                               # (m, 3) edge ids
    # uses by any OTHER triangle, counting copies of one triangle once: a part written whole two or three times over
    # (a real file, 21 Dec: every triangle three times) has every neighbour copied too, and is a face written over,
    # not a wall two regions share
    used_by = unique_rows(np.c_[einv, np.tile(set_ids, 3)])
    sets_on_edge = np.bincount(used_by[:, 0], minlength=int(einv.max()) + 1)
    others = sets_on_edge[edge_of] - 1
    if not copies_once:
        others = np.bincount(einv, minlength=int(einv.max()) + 1)[edge_of] - k[:, None]
    doubled = k > 1
    # copies that all run the SAME way round are one face written twice; copies facing opposite
    # ways are the two sides of a zero-thickness sheet (a baffle), which is kept
    rot = np.argmin(t, axis=1)
    oriented = np.stack([t[np.arange(m), rot], t[np.arange(m), (rot + 1) % 3],
                         t[np.arange(m), (rot + 2) % 3], group], axis=1)
    _, oriented_id = unique_rows(oriented, return_inverse=True)
    pairs = unique_rows(np.c_[set_ids, oriented_id])
    ways = np.bincount(pairs[:, 0], minlength=len(copies))
    same_way = ways[set_ids] == 1
    sliver = doubled & same_way & ((others == 0).sum(axis=1) >= 2)
    written_twice = doubled & ~sliver & (others.max(axis=1) <= 1)
    is_first = np.zeros(m, dtype=bool)
    is_first[first] = True
    drop[sliver] = True
    drop[written_twice & ~is_first] = True
    return drop


def _consistent_flips(t: np.ndarray) -> np.ndarray:
    """Which triangles to turn so that neighbours agree, across edges exactly two triangles share.
    Per connected piece the smaller set is turned. Edges shared by three or more (a junction of
    regions) are not walked: there is no single right answer across them.

    All pieces at once, whatever their number: every triangle stands here twice, as it is and turned, and is joined to its
    neighbour the way that agrees with it. A piece then falls into two halves, and the half with its first triangle as it is
    says who faces like that one. Where the two halves are one (a Moebius band: no way of turning makes it agree) the
    triangles are followed from the first, neighbour by neighbour."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    m = len(t)
    he = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    _, edge, uses = unique_rows(np.sort(he, axis=1), return_inverse=True, return_counts=True)
    two = np.flatnonzero(uses[edge] == 2)
    a, b = two[np.argsort(edge[two], kind="stable")].reshape(-1, 2).T
    fa, fb = a % m, b % m
    # walked the same way along the shared edge -> the two triangles disagree
    disagree = np.all(he[a] == he[b], axis=1)
    if not disagree.any():
        return np.zeros(m, dtype=bool)
    one = np.ones(2 * len(fa), dtype=np.int8)
    _, piece = connected_components(coo_matrix((one[:len(fa)], (fa, fb)), shape=(m, m)), directed=False)
    _, half = connected_components(coo_matrix((one, (np.r_[fa, fa + m], np.r_[fb + m * disagree, fb + m * ~disagree])),
                                              shape=(2 * m, 2 * m)), directed=False)
    _, first, size = np.unique(piece, return_index=True, return_counts=True)
    turn = half[:m] != half[first[piece]]
    no_way = np.unique(piece[half[:m] == half[m:]])
    if len(no_way):
        # weight 2 = the pair disagrees, 1 = it agrees (0 would vanish from a sparse matrix), each pair once: a matrix adds
        # up what is given twice, and two triangles with two sides in common would be told to disagree
        _, once = unique_rows(np.c_[np.minimum(fa, fb), np.maximum(fa, fb)], return_index=True)
        x, y = fa[once], fb[once]
        graph = coo_matrix((np.tile(disagree[once].astype(np.int8) + 1, 2), (np.r_[x, y], np.r_[y, x])), shape=(m, m)).tocsr()
        for k in no_way.tolist():
            _follow(graph, int(first[k]), turn)
    # the majority of the piece keeps its facing
    return turn ^ (np.bincount(piece, weights=turn) * 2 > size)[piece]


def _follow(graph, root: int, turn: np.ndarray) -> None:
    """The triangles of `root`'s piece turned to face as it does, each as the neighbour it is reached from says."""
    from scipy.sparse.csgraph import breadth_first_order

    order, pred = breadth_first_order(graph, root, directed=False, return_predecessors=True)
    nodes, parents = order[1:], pred[order[1:]]
    odd = np.asarray(graph[nodes, parents]).ravel() == 2
    turn[root] = False
    for node, parent, other in zip(nodes.tolist(), parents.tolist(), odd.tolist(), strict=True):
        turn[node] = turn[parent] ^ other


def safe_solid_name(name: str) -> str:
    """A name an STL solid line, and an OpenFOAM patch after it, can carry unchanged - and that
    no mesher keeps for itself: a part called "outer" is written as outer_patch, the spelling the
    declaration gives a wall typed "outer" (contracts/patch_names.case_name), so the two meet."""
    from meshpipeline.contracts.patch_names import MAX_NAME_LENGTH, unreserved

    s = _NAME_UNSAFE.sub("_", str(name or "").strip()).strip("_.")[:MAX_NAME_LENGTH]
    return unreserved(s) if s else s


def named_groups(mesh: SurfaceMesh) -> dict[str, np.ndarray]:
    """Triangle masks per meaningful, distinct, file-given name; {} when the file names fewer than
    two separable groups (one name, or none, is one surface)."""
    from meshpipeline.cad.regions import _meaningful

    by_name: dict[str, np.ndarray] = {}
    owner: dict[str, str] = {}              # written name -> the file's own spelling of it
    for gi, raw in enumerate(mesh.names):
        name = safe_solid_name(raw)
        if not _meaningful(name):
            continue
        mask = np.asarray(mesh.group == gi, dtype=bool)
        if not mask.any():
            continue
        # two different names that clean to the same text ("inlet 1" and "inlet_1", or two long
        # names alike in their first 64 characters) stay two boundaries
        n = 2
        base = name
        while name in owner and owner[name] != str(raw):
            name = f"{base[:60]}_{n}"
            n += 1
        owner[name] = str(raw)
        if name in by_name:
            mask = np.logical_or(by_name[name], mask)
        by_name[name] = mask
    if len(by_name) < 2:
        return {}
    covered = np.zeros(mesh.n_triangles, dtype=bool)
    for m in by_name.values():
        covered |= m
    if not covered.all():
        rest = UNNAMED_SOLID
        while rest in by_name:
            rest += "_"
        by_name[rest] = ~covered
    return by_name


def write_binary_stl(path: Path, corners: np.ndarray) -> None:
    """Plain binary STL: an 80-byte header that never starts with "solid", unit normals."""
    corners = np.asarray(corners, dtype=np.float64).reshape(-1, 3, 3)
    n = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, ln, out=np.zeros_like(n), where=ln > 0)
    rec = np.zeros(len(corners), dtype=[("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"] = n
    rec["v"] = corners
    header = b"binary STL written by Hexera ingest".ljust(80, b" ")
    with Path(path).open("wb") as fh:
        fh.write(header)
        fh.write(np.uint32(len(corners)).tobytes())
        fh.write(rec.tobytes())


def write_ascii_solids(path: Path, solids: dict[str, np.ndarray]) -> None:
    """Multi-solid ASCII STL - the encoding the rest of the system already reads names from
    (cad/stl_io.read_stl_solids): each named group becomes one solid, which becomes one patch."""
    with Path(path).open("w", encoding="ascii", newline="\n") as fh:
        for name, corners in solids.items():
            c = np.asarray(corners, dtype=np.float64).reshape(-1, 3, 3)
            nrm = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
            ln = np.linalg.norm(nrm, axis=1, keepdims=True)
            nrm = np.divide(nrm, ln, out=np.zeros_like(nrm), where=ln > 0)
            fh.write(f"solid {name}\n")
            rows = np.hstack([nrm, c.reshape(-1, 9)])
            for r in rows:
                fh.write(
                    f"facet normal {r[0]:.6g} {r[1]:.6g} {r[2]:.6g}\n outer loop\n"
                    f"  vertex {r[3]:.9g} {r[4]:.9g} {r[5]:.9g}\n"
                    f"  vertex {r[6]:.9g} {r[7]:.9g} {r[8]:.9g}\n"
                    f"  vertex {r[9]:.9g} {r[10]:.9g} {r[11]:.9g}\n endloop\nendfacet\n")
            fh.write(f"endsolid {name}\n")


def write_canonical_stl(mesh: SurfaceMesh, path: Path) -> tuple[str, ...]:
    """The canonical surface file. Binary when the file names fewer than two groups; multi-solid
    ASCII when it names more, so the names reach the engines as patch names. Returns the names."""
    groups = named_groups(mesh)
    corners = mesh.corners()
    if not groups:
        write_binary_stl(path, corners)
        return ()
    write_ascii_solids(path, {name: corners[mask] for name, mask in groups.items()})
    return tuple(groups)


def read_stl(path: Path) -> SurfaceMesh:
    """Any STL - binary, ASCII, upper or lower case, one solid or many - as a SurfaceMesh."""
    from meshpipeline.cad.stl_io import StlReadError, stl_layout

    data = Path(path).read_bytes()
    try:
        layout = stl_layout(data[:4096], len(data))
    except StlReadError as exc:
        raise SurfaceError(str(exc)) from exc
    if layout.binary and layout.triangles > 0:
        # the layout reads the records the file holds, whatever its count field or header says
        rec = np.frombuffer(data[84:84 + 50 * layout.triangles],
                            dtype=[("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
        corners = rec["v"].astype(np.float64)
        return _from_corners(corners)
    return _read_ascii_stl(data.decode("latin-1"))


_ASCII_TOKEN = re.compile(r"(?im)^\s*(solid|endsolid|vertex)\b[ \t]*(.*)$")


def _read_ascii_stl(text: str) -> SurfaceMesh:
    names: list[str] = []
    verts: list[list[float]] = []
    vgroup: list[int] = []
    current = -1
    for kw, rest in _ASCII_TOKEN.findall(text):
        k = kw.lower()
        if k == "vertex":
            parts = rest.split()
            verts.append([float(parts[0]), float(parts[1]), float(parts[2])])
            vgroup.append(current)
        elif k == "solid":
            name = rest.strip()
            names.append(name)
            current = len(names) - 1
        else:
            current = -1
    if len(verts) < 3:
        raise SurfaceError("the STL file holds no triangles")
    usable = len(verts) - len(verts) % 3
    corners = np.asarray(verts[:usable], dtype=np.float64).reshape(-1, 3, 3)
    groups = np.asarray(vgroup[:usable:3], dtype=np.int64)
    mesh = _from_corners(corners)
    mesh.group = groups
    mesh.names = names
    return mesh


def _from_corners(corners: np.ndarray) -> SurfaceMesh:
    corners = np.asarray(corners, dtype=np.float64).reshape(-1, 3, 3)
    pts = corners.reshape(-1, 3)
    tris = np.arange(len(pts), dtype=np.int64).reshape(-1, 3)
    return SurfaceMesh(pts, tris)


def stats(mesh: SurfaceMesh) -> dict:
    """What the round trip is checked on: size, area, closedness, enclosed volume, triangles."""
    c = mesh.corners()
    lo, hi = mesh.points[np.unique(mesh.triangles)].min(axis=0), \
        mesh.points[np.unique(mesh.triangles)].max(axis=0)
    cross = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
    area = float(0.5 * np.linalg.norm(cross, axis=1).sum())
    # Watertightness is a property of the geometry, not of how the file shared its vertices:
    # coincident corners are one point however many times the file repeats them.
    _, inv = unique_rows(c.reshape(-1, 3), return_inverse=True)
    t = inv.reshape(-1, 3)
    e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    _, counts = unique_rows(e, return_counts=True)
    open_edges = int((counts == 1).sum())
    nonmanifold = int((counts > 2).sum())
    watertight = open_edges == 0 and nonmanifold == 0
    volume = float(np.einsum("ij,ij->i", c[:, 0], np.cross(c[:, 1], c[:, 2])).sum() / 6.0) \
        if watertight else None
    return {"triangles": int(len(c)), "bounds_min": [float(v) for v in lo],
            "bounds_max": [float(v) for v in hi], "area": area, "open_edges": open_edges,
            "nonmanifold_edges": nonmanifold, "watertight": watertight,
            "volume": abs(volume) if volume is not None else None}
