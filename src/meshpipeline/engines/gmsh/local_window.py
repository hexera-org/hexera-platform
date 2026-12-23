# Responsibility: A local fix on a large tetrahedral mesh at the cost of its area, not of the mesh: the elements round the area are cut out as a small mesh, the region tools work on it, and only the rows that changed go back into the whole.
# Owns: how wide the cut is (from the area's own elements, widened when a tool reaches its rim, the whole mesh when that is most of it) and what goes back: the elements, the surface triangles, the CAD-edge lines, and the nodes on their CAD entities.
# Boundaries: never changes an element outside the area (checked on the rows, and refused); the tools themselves are engines/gmsh/fea_region_tools.
# Collaborates with: engines/gmsh/fea_region_tools.py, engines/gmsh/msh_file.py, engineer/routes/gmsh_fea.py (a rework).
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from meshpipeline.engines.gmsh import cell_script as CS
from meshpipeline.engines.gmsh import fea_region_tools as RT
from meshpipeline.engines.gmsh.abaqus_deck import GMSH_TET10_TO_SOLVER, SolidMesh
from meshpipeline.engines.gmsh.abaqus_deck import tri_numbers as _keys
from meshpipeline.engines.gmsh.msh_file import Elements, MshFile, Nodes

#: the first cut's width round the area, in the area's own longer element edges (their 90th percentile); a tool that
#: reaches the rim gets a cut twice as wide
REACH = 5.0
#: two nodes this near each other (mm) are at one place: rounding in the metres the tools work in, nothing more
SAME_PLACE_MM = 1e-6
#: a cut that would hold more than this share of the mesh is the whole mesh
WHOLE_SHARE = 0.5
#: a solver row back in gmsh's node order (the order is its own inverse)
_BACK = np.argsort(np.asarray(GMSH_TET10_TO_SOLVER))


@dataclass
class Whole:
    """A tetrahedral mesh file laid out for the cut: its elements in the file's order."""

    msh: MshFile
    ids: np.ndarray                      # (N,) node tags
    xyz: np.ndarray                      # (N, 3) mm
    row: np.ndarray                      # node tag -> row
    tags: np.ndarray                     # (E,) element tags
    conn: np.ndarray                     # (E, 4|10) node tags, gmsh's order
    vol: np.ndarray                      # (E,)
    mid: np.ndarray                      # (E, 3) mm, the corners' middle
    tri: np.ndarray                      # (T, 3) node tags
    tri_face: np.ndarray                 # (T,)
    #: per element: the limits it is past (bit by bit), and its shape as the tools hold it (engineer/gmsh_facts.EACH)
    each: dict[str, np.ndarray] = field(default_factory=dict)
    #: the CAD faces whose triangles or nodes a change touched
    changed_faces: set[int] = field(default_factory=set)
    _round: tuple | None = None

    def round_node(self, r: int) -> list[int]:
        """The elements that hold the node in row `r` as a corner."""
        if self._round is None:
            from scipy.sparse import coo_matrix
            n = len(self.conn)
            at = coo_matrix((np.ones(4 * n, np.int8), (self.row[self.conn[:, :4]].ravel(), np.repeat(np.arange(n), 4))),
                            shape=(len(self.ids), n)).tocsr()
            self._round = (at.indptr, at.indices)
        ptr, el = self._round
        return el[ptr[r]:ptr[r + 1]].tolist()

    @classmethod
    def of(cls, msh: MshFile, each: dict[str, np.ndarray]) -> Whole:
        ids, xyz, _ = msh.getNodes()
        xyz = xyz.reshape(-1, 3)
        row = np.full(int(ids.max()) + 1, -1, np.int64)
        row[ids] = np.arange(len(ids))
        solid = [b for b in msh.elements if b.dim == 3]
        rows = np.concatenate([b.rows for b in solid])
        conn = rows[:, 1:]
        r = row[conn[:, :4]]
        mid = (xyz[r[:, 0]] + xyz[r[:, 1]] + xyz[r[:, 2]] + xyz[r[:, 3]]) / 4.0
        flat = [b for b in msh.elements if b.dim == 2 and b.kind in (2, 9)]
        return cls(msh, ids, xyz, row, rows[:, 0], conn,
                   np.concatenate([np.full(len(b.rows), b.ent, np.int64) for b in solid]), mid,
                   np.concatenate([b.rows[:, 1:4] for b in flat]) if flat else np.zeros((0, 3), np.int64),
                   np.concatenate([np.full(len(b.rows), b.ent, np.int64) for b in flat]) if flat
                   else np.zeros(0, np.int64), each)

    # ------------------------------------------------------------------------------------------- the area asked
    def area(self, where: dict) -> tuple[np.ndarray, str]:
        """(the elements asked for as rows, the place in words): faces (their elements and two layers), a box, a ball, in mm,
        several of them, or every element past a limit (`bad`)."""
        if where.get("bad"):
            return np.flatnonzero(self.each["past"]), "every element past a limit"
        if where.get("places"):
            got = [self.area(w) for w in where["places"]]
            return np.unique(np.concatenate([r for r, _w in got])), f"{len(got)} places: " + ", ".join(w for _r, w in got[:3]) + (", ..." if len(got) > 3 else "")
        if where.get("faces"):
            want = [int(str(f)[1:]) for f in where["faces"]]
            tri = self.tri[np.isin(self.tri_face, want)]
            on = np.zeros(len(self.row), bool)
            on[tri.ravel()] = True
            near = np.flatnonzero(on[self.conn[:, :4]].sum(axis=1) >= 3)
            fk = _keys(self.conn[near][:, :4][:, RT.TET_FACES].reshape(-1, 3))
            rows = near[np.isin(fk, _keys(tri)).reshape(-1, 4).any(axis=1)]
            bodies = np.unique(self.vol[rows])
            for _ in range(2):
                on = np.zeros(len(self.row), bool)
                on[self.conn[rows][:, :4].ravel()] = True
                rows = np.flatnonzero(on[self.conn[:, :4]].any(axis=1) & np.isin(self.vol, bodies))
            return rows, ", ".join(map(str, where["faces"]))
        if where.get("box"):
            b = np.asarray([float(v) for v in where["box"]])
            inside = np.all((self.mid >= b[:3]) & (self.mid <= b[3:]), axis=1)
            return np.flatnonzero(inside), "the box " + ", ".join(f"{v:g}" for v in b) + " mm"
        p, r = np.asarray([float(v) for v in where["point"]]), float(where["radius_mm"])
        return (np.flatnonzero(np.linalg.norm(self.mid - p, axis=1) <= r),
                f"{r:g} mm round (" + ", ".join(f"{v:g}" for v in p) + ")")

    def edge(self, rows: np.ndarray) -> float:
        X = self.xyz[self.row[self.conn[rows][:, :4]]]
        return float(np.percentile([np.linalg.norm(X[:, a] - X[:, b], axis=1) for a, b in RT.EDGES], 90))


def near(points: np.ndarray, area: np.ndarray, reach: float) -> np.ndarray:
    """Which `points` lie within `reach` of the places `area`: those in the area's box first, then by distance."""
    from scipy.spatial import cKDTree

    out = np.all((points >= area.min(axis=0) - reach) & (points <= area.max(axis=0) + reach), axis=1)
    at = np.flatnonzero(out)
    d = cKDTree(area).query(points[at], distance_upper_bound=reach, workers=-1)[0]
    out[at[~np.isfinite(d)]] = False
    return out


def _cut(w: Whole, rows: np.ndarray, reach: float) -> tuple[SolidMesh, np.ndarray, RT.Rim | None]:
    """(the elements within `reach` of the area as a mesh of their own in metres, their rows in the whole, its rim -
    None when it is the whole mesh)."""
    sel = near(w.mid, w.mid[rows], reach)
    # (and always every element on a corner of the area: what is read on the area's corners - the surface a line
    # across a wall starts from - is all there, however narrow the cut)
    own = np.zeros(len(w.row), bool)
    own[w.conn[rows][:, :4].ravel()] = True
    sel |= own[w.conn[:, :4]].any(axis=1)
    if sel.mean() > WHOLE_SHARE:
        sel[:] = True
    mine = np.flatnonzero(sel)
    conn = w.conn[mine]
    held = np.unique(conn)
    in_cut = np.zeros(len(w.row), bool)
    in_cut[held] = True
    tris = np.flatnonzero(in_cut[w.tri].all(axis=1))
    fk = _keys(conn[:, :4][:, RT.TET_FACES].reshape(-1, 3))
    tris = tris[np.isin(_keys(w.tri[tris]), fk)]
    faces = {int(t): w.tri[tris[w.tri_face[tris] == t]] for t in np.unique(w.tri_face[tris])}
    solver = conn[:, list(GMSH_TET10_TO_SOLVER)] if conn.shape[1] == 10 else conn
    mesh = SolidMesh(node_ids=held, xyz=w.xyz[w.row[held]] * 1e-3, elements=np.array(solver), element_volume=w.vol[mine],
                     faces=faces, element_tags=w.tags[mine].copy(), by_tag=True)
    # (the mesh's own figures are known, so no tool measures it again)
    RT.known_limits(mesh, 2 if conn.shape[1] == 10 else 1, RT.limits_of_bits(w.each["past"], w.each["held_shape"]))
    if len(mine) == len(w.tags):
        return mesh, mine, None
    # the rim: the nodes an element outside holds too, the faces the cut goes through, and the two layers of elements
    # next to them (a size is read on every element round a node, so a tool may come no nearer than that)
    out = np.zeros(len(w.row), bool)
    out[w.conn[~sel].ravel()] = True
    shared = held[out[held]]
    on, near_rim = out, np.zeros(len(mine), bool)
    for _ in range(2):
        near_rim = on[conn[:, :4]].any(axis=1)
        on = on.copy()
        on[conn[near_rim][:, :4].ravel()] = True
    past, worst = w.each["past"][~sel], w.each["held_shape"][~sel]
    return mesh, mine, RT.Rim(tags=np.sort(mesh.element_tags[near_rim]), nodes=shared,
                              outside=RT.limits_of_bits(past, worst), rest=_Rest(w, sel))


def rework(w: Whole, cad, tool: str, rows: np.ndarray, args: dict, measure: Callable) -> tuple[Whole, RT.ToolResult]:
    """One region tool on the area `rows`: (the whole mesh with the change in it, the tool's answer). An area that
    reaches into several bonded bodies is worked one body at a time, each on a cut of its own and put back before the
    next: a body that needs a wider cut costs the others nothing (22 Dec: the search on one body, 63 s, was made
    twice over because the next one reached the rim)."""
    with RT.remembering():
        return _rework(w, cad, tool, rows, args, measure)


def _rework(w: Whole, cad, tool: str, rows: np.ndarray, args: dict, measure: Callable) -> tuple[Whole, RT.ToolResult]:
    bodies = RT.bodies_of(w.vol, rows) if tool != CS.TOOL else []          # (a script has every body there at once)
    if not bodies:
        got = _on_a_cut(w, cad, tool, rows, args)
        return (put_back(w, got, cad, measure) if got.ok else w), got
    tags, results = w.tags, []
    for b, mine in bodies:
        got = _on_a_cut(w, cad, tool, np.flatnonzero(np.isin(w.tags, tags[mine])), args)
        if got.ok:
            w = put_back(w, got, cad, measure)
        results.append((b, got))
    return w, RT.together(None, results, [])


class _Rest:
    """The whole mesh outside a cut, for a line that runs on past the cut's edge (fea_region_tools._Cells): nothing there
    changes, so it is walked as it is, and left for the cut again where the line comes back into it."""

    def __init__(self, w: Whole, cut: np.ndarray):
        self.w, self.cut = w, cut
        self.back: RT._Cells | None = None

    def corners(self, t: int) -> np.ndarray:
        w = self.w
        return w.xyz[w.row[w.conn[t, :4]]] * 1e-3

    def enter(self, cells, face: np.ndarray) -> tuple | None:
        """From the cut's `cells` through its face with these node tags."""
        self.back = cells
        return self._behind(face, -1, inside=False)

    def across(self, t: int, k: int) -> tuple | None:
        return self._behind(self.w.conn[t, list(RT.TET_FACES[k])], t, inside=True)

    def _behind(self, face: np.ndarray, t: int, *, inside: bool) -> tuple | None:
        w = self.w
        a, b, c = (set(w.round_node(int(r))) for r in w.row[face])
        for e in a & b & c:
            if e == t or (self.cut[e] and not inside):
                continue
            skip = int(np.flatnonzero(~np.isin(w.conn[e, :4], face))[0])
            if not self.cut[e]:
                return self, e, skip
            back = self.back
            assert back is not None and back.rim is not None and back.rim.known is not None, "entered from the cut"
            row = back.row_of(int(w.tags[e]))           # (its corners in the cut's own order)
            tags = back.rim.known[2][back.C[row]]
            return back, row, int(np.flatnonzero(~np.isin(tags, face))[0])
        return None


def _on_a_cut(w: Whole, cad, tool: str, rows: np.ndarray, args: dict) -> RT.ToolResult:
    """The tool on a cut wide enough that it never reaches its rim. The result's mesh is the cut's (put_back takes it);
    its counts of elements past a limit are the whole mesh's."""
    if not len(rows):
        return RT.ToolResult(False, None, note="the region is empty")
    reach = REACH * w.edge(rows)
    while True:
        mesh, mine, rim = _cut(w, rows, reach)
        a = {**args, "region": RT.Region(frozenset(np.searchsorted(mine, rows).tolist()))}
        if a.get("most_elements"):
            a["most_elements"] = max(int(a["most_elements"]) - (len(w.tags) - len(mine)), 1)
        try:
            with RT.inside(rim):
                got = CS.run_one(mesh, cad, np.searchsorted(mine, rows), a) if tool == CS.TOOL else RT.apply_tool(mesh, cad, tool, a)
        except RT.PastTheRim:
            reach *= 2.0
            continue
        got.measured["cut"] = len(mine)
        got.base = mesh
        return got


# ------------------------------------------------------------------------------------------------- putting it back
def put_back(w: Whole, got: RT.ToolResult, cad, measure: Callable[[np.ndarray], dict[str, np.ndarray]]) -> Whole:
    """The whole mesh with the change in it: the elements the tool replaced or whose nodes it moved, the triangles and
    CAD-edge lines on them, and their nodes. ValueError when a node an element outside the cut holds would change."""
    old, new = got.base, got.mesh
    o_tag, n_tag = np.asarray(old.element_tags, np.int64), np.asarray(new.element_tags, np.int64)
    fresh = ~np.isin(n_tag, o_tag)
    gone = o_tag[~np.isin(o_tag, n_tag)]
    o_ids, n_ids = np.asarray(old.node_ids, np.int64), np.asarray(new.node_ids, np.int64)
    n_row = np.full(int(max(o_ids.max(), n_ids.max())) + 1, -1, np.int64)
    n_row[n_ids] = np.arange(len(n_ids))
    was_new = ~np.isin(n_ids, o_ids)
    stay = o_ids[n_row[o_ids] >= 0]
    o_row = np.full(len(n_row), -1, np.int64)
    o_row[o_ids] = np.arange(len(o_ids))
    moved = stay[np.any(np.asarray(old.xyz)[o_row[stay]] != np.asarray(new.xyz)[n_row[stay]], axis=1)]
    lost = o_ids[n_row[o_ids] < 0]
    # nothing an element outside the cut stands on may change
    is_lost, is_moved = np.zeros(len(w.row), bool), np.zeros(len(w.row), bool)      # (by node tag)
    is_lost[lost], is_moved[moved] = True, True
    outside = np.ones(len(w.tags), bool)
    outside[np.isin(w.tags, o_tag)] = False
    if (is_lost | is_moved)[w.conn[outside]].any():
        raise ValueError("an element outside the area would have changed")
    # numbers of the whole mesh for what is new
    top = int(w.ids.max())
    name = np.arange(len(n_row), dtype=np.int64)
    name[n_ids[was_new]] = top + 1 + np.arange(int(was_new.sum()))
    e_top = max(int(b.rows[:, 0].max()) for b in w.msh.elements if len(b.rows))
    el = np.asarray(new.elements, np.int64)
    fresh_solver = name[el[fresh]]
    fresh_conn = fresh_solver[:, _BACK] if el.shape[1] == 10 else fresh_solver
    fresh_vol = np.asarray(new.element_volume, np.int64)[fresh]
    fresh_tags = e_top + 1 + np.arange(len(fresh_conn))
    e_top += len(fresh_conn)

    off: dict[int, tuple[int, int]] = {}            # a node moved off the edge or corner it stood on -> where it is
    place: dict[int, tuple[int, int]] = {}          # a new node -> the CAD entity it lies on (else its solid)
    blocks: list[Elements] = []
    # the surface triangles
    mids = _middles(name[el]) if el.shape[1] == 10 else None
    for b in w.msh.elements:
        if b.dim != 2 or b.kind not in (2, 9):
            continue
        was, now = old.faces.get(b.ent), new.faces.get(b.ent)
        was = np.zeros((0, 3), np.int64) if was is None else np.asarray(was, np.int64)[:, :3]
        now = np.zeros((0, 3), np.int64) if now is None else name[np.asarray(now, np.int64)[:, :3]]
        kw, kn = _keys(was), _keys(now)
        add, drop = now[~np.isin(kn, kw)], kw[~np.isin(kw, kn)]
        rows = b.rows[~np.isin(_keys(b.rows[:, 1:4]), drop)]
        rows, remade = _with_middles(rows, is_lost, mids)
        if not len(add) and not len(drop) and not remade:
            continue
        if len(add):
            if mids is not None:
                add = np.concatenate([add, _mid_of(mids, add[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)).reshape(-1, 3)],
                                     axis=1)
            for v in np.unique(add).tolist():
                place.setdefault(v, (2, b.ent))
            rows = np.concatenate([rows, np.column_stack([e_top + 1 + np.arange(len(add)), add])])
            e_top += len(add)
        blocks.append(Elements(2, b.ent, b.kind, rows))
    lines, e_top = _lines(w, old, new, name, cad, mids, place, e_top, is_lost, is_moved, off)
    blocks += lines + _points(w, new, name, was_new, place, {b.ent: b for b in lines}, is_lost, is_moved, off)

    changed = {(b.dim, b.ent, b.kind): b for b in blocks}
    for b in w.msh.elements:
        if b.dim != 3:
            continue
        keep = ~np.isin(b.rows[:, 0], gone)
        mine = fresh_vol == b.ent
        if keep.all() and not mine.any():
            continue
        changed[(3, b.ent, b.kind)] = Elements(3, b.ent, b.kind, np.concatenate(
            [b.rows[keep], np.column_stack([fresh_tags[mine], fresh_conn[mine]])]))
    msh = MshFile(w.msh.head, w.msh.without_periodic() if len(lost) else w.msh.tail, w.msh.bounds,
                  _nodes(w, new, n_row, name, was_new, is_moved, is_lost, place, off, fresh_conn, fresh_vol),
                  [changed.get((b.dim, b.ent, b.kind), b) for b in w.msh.elements])
    out = Whole.of(msh, {})
    out.changed_faces = (w.changed_faces | {b.ent for b in blocks if b.dim == 2}
                         | set(np.unique(w.tri_face[is_moved[w.tri].any(axis=1)]).tolist()))
    # measured again only where an element is new or stands on a moved node
    order = np.full(int(max(w.tags.max(), out.tags.max())) + 1, -1, np.int64)
    order[w.tags] = np.arange(len(w.tags))
    from_ = order[out.tags]
    on_moved = np.zeros(len(out.row), bool)
    on_moved[moved] = True
    redo = np.flatnonzero((from_ < 0) | on_moved[out.conn].any(axis=1))
    # every element kept is the one it was
    same = np.flatnonzero(from_ >= 0)
    if not np.array_equal(out.conn[same], w.conn[from_[same]]):
        raise ValueError("an element outside the area would have changed")
    c = out.conn[redo]
    fresh_each = measure(out.xyz[out.row[c[:, list(GMSH_TET10_TO_SOLVER)] if c.shape[1] == 10 else c]])
    for k, v in w.each.items():
        out.each[k] = v[np.maximum(from_, 0)]
        out.each[k][redo] = fresh_each[k]
    return out


def _middles(el: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(edge keys sorted, the midside node on each) of 10-node elements in the solver's order."""
    e = np.concatenate([el[:, [a, b]] for a, b in RT.EDGES])
    k = RT._key2(e[:, 0], e[:, 1], 1 << 32)
    m = np.concatenate([el[:, 4 + j] for j in range(6)])
    o = np.argsort(k)
    return k[o], m[o]


def _mid_of(mids: tuple[np.ndarray, np.ndarray], pairs: np.ndarray) -> np.ndarray:
    return mids[1][np.searchsorted(mids[0], RT._key2(pairs[:, 0], pairs[:, 1], 1 << 32))]


def _with_middles(rows: np.ndarray, is_lost: np.ndarray, mids) -> tuple[np.ndarray, bool]:
    """Triangles or lines that stay between the same corners, with the midside nodes the elements on them have now."""
    hit = np.flatnonzero(is_lost[rows[:, 1:]].any(axis=1)) if mids is not None else np.zeros(0, np.int64)
    if not len(hit):
        return rows, False
    corners = 2 if rows.shape[1] == 4 else 3           # (a line of 3 nodes, a triangle of 6)
    rows = np.array(rows)
    ring = [0, 1] if corners == 2 else [0, 1, 1, 2, 2, 0]
    rows[hit, 1 + corners:] = _mid_of(mids, rows[hit][:, 1:][:, ring].reshape(-1, 2)).reshape(len(hit), -1)
    return rows, True


def _sides(faces: dict[int, np.ndarray], name: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    """(edges, the CAD face each is seen from) of the surface triangles."""
    e, f = [np.zeros((0, 2), np.int64)], [np.zeros(0, np.int64)]
    for t, rows in faces.items():
        r = np.asarray(rows, np.int64)[:, :3]
        r = r if name is None else name[r]
        e.append(r[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2))
        f.append(np.full(3 * len(r), int(t), np.int64))
    return np.concatenate(e), np.concatenate(f)


def _lines(w: Whole, old, new, name, cad, mids, place, e_top: int, is_lost: np.ndarray,
           is_moved: np.ndarray, off: dict[int, tuple[int, int]]) -> tuple[list[Elements], int]:
    """The CAD edges' line elements after the change: a line whose edge no triangle has any more goes, and a new edge
    between two CAD faces is a line on the CAD edge they share there. (The seam a round face closes on is no edge of the
    part: the surface is laid across it there, and its lines go; a node moved off it is a node of the face.)"""
    eo, fo = _sides(old.faces, None)
    en, fn = _sides(new.faces, name)
    big = 1 << 32
    ko, kn = RT._key2(eo[:, 0], eo[:, 1], big), RT._key2(en[:, 0], en[:, 1], big)
    gone = np.setdiff1d(ko, kn)
    u, first, inv = np.unique(kn, return_index=True, return_inverse=True)
    lo, hi = np.full(len(u), np.iinfo(np.int64).max), np.zeros(len(u), np.int64)
    np.minimum.at(lo, inv, fn)
    np.maximum.at(hi, inv, fn)
    edge = u[lo != hi]
    made = np.flatnonzero((lo != hi) & ~np.isin(u, ko))
    add: dict[int, list[tuple[int, int]]] = {}
    if len(made):
        X = np.zeros((int(name.max()) + 1, 3))
        ids = np.asarray(new.node_ids, np.int64)
        X[name[ids]] = np.asarray(new.xyz)
        for i in made.tolist():
            pa, pb = (int(v) for v in en[first[i]])
            c = cad.curve_between(int(lo[i]), int(hi[i]), 0.5 * (X[pa] + X[pb]))
            if c is not None:
                add.setdefault(int(c), []).append((pa, pb))
    out = []
    for b in w.msh.elements:
        if b.dim != 1:
            continue
        pairs = np.asarray(add.pop(b.ent, []), np.int64).reshape(-1, 2)
        key = RT._key2(b.rows[:, 1], b.rows[:, 2], big)
        keep = ~np.isin(key, gone) & (~is_moved[b.rows[:, 1:3]].any(axis=1) | np.isin(key, edge))
        rows, remade = _with_middles(b.rows[keep], is_lost, mids)
        if keep.all() and not len(pairs) and not remade:
            continue
        if len(pairs):
            if b.kind == 8:
                pairs = np.column_stack([pairs, _mid_of(mids, pairs)])
            for v in np.unique(pairs).tolist():
                place[v] = (1, b.ent)
            rows = np.concatenate([rows, np.column_stack([e_top + 1 + np.arange(len(pairs)), pairs])])
            e_top += len(pairs)
        out.append(Elements(1, b.ent, b.kind, rows))
        went = b.rows[~keep][:, 1:]
        for r in went[is_moved[went].any(axis=1)]:
            face = int(fo[np.flatnonzero((eo == r[0]).any(axis=1))[0]])
            off.update((int(v), (2, face)) for v in r[is_moved[r]] if not (rows[:, 1:] == v).any())
    return out, e_top


def _points(w: Whole, new, name, was_new, place, lines, is_lost, is_moved, off) -> list[Elements]:
    """The CAD corners' point elements after the change: a corner whose node was made anew names the new one there; where
    the seam of a round face ends is no corner of the part, and has none once its node is gone or has slid away."""
    out = []
    ids = name[np.asarray(new.node_ids, np.int64)[was_new]]
    X = np.asarray(new.xyz, float)[was_new] * 1e3
    for b in w.msh.elements:
        if b.dim != 0 or not (is_lost | is_moved)[b.rows[:, 1:]].any():
            continue
        rows = []
        for e, v in b.rows[:, :2].tolist():
            if is_moved[v]:
                on = [n.ent for n in w.msh.elements if n.dim == 1 and (lines.get(n.ent, n).rows[:, 1:] == v).any()]
                if on:
                    off[v] = (1, on[0])
                continue
            if is_lost[v]:
                d = np.linalg.norm(X - w.xyz[w.row[v]], axis=1) if len(X) else np.zeros(0)
                if not len(d) or d.min() > SAME_PLACE_MM:
                    continue
                v = int(ids[int(np.argmin(d))])
                place[v] = (0, b.ent)
            rows.append([e, v])
        out.append(Elements(0, b.ent, b.kind, np.asarray(rows, np.int64).reshape(-1, 2)))
    return out


def _nodes(w: Whole, new, n_row, name, was_new, is_moved, is_lost, place, off, fresh_conn, fresh_vol) -> list[Nodes]:
    """The node blocks after the change: lost nodes gone, moved ones where they are now, new ones on their entity."""
    xyz = np.asarray(new.xyz, float) * 1e3
    ids = np.asarray(new.node_ids, np.int64)
    solid = np.zeros(int(name.max()) + 1, np.int64)
    if len(fresh_conn):
        solid[fresh_conn.ravel()] = np.repeat(fresh_vol, fresh_conn.shape[1])
    add: dict[tuple[int, int], list[int]] = {}
    for i in np.flatnonzero(was_new).tolist():
        v = int(name[ids[i]])
        add.setdefault(place.get(v) or (3, int(solid[v])), []).append(i)
    out, left = [], is_lost.copy()
    for v, at in off.items():
        left[v] = True
        add.setdefault(at, []).append(int(n_row[v]))
    for b in w.msh.nodes:
        more = add.pop((b.dim, b.ent), [])
        drop, shift = left[b.tags], is_moved[b.tags]
        if not more and not drop.any() and not shift.any():
            out.append(b)
            continue
        X = np.array(b.xyz[:, :3])
        X[shift] = xyz[n_row[b.tags[shift]]]
        out.append(Nodes(b.dim, b.ent, np.concatenate([b.tags[~drop], name[ids[more]]]),
                         np.concatenate([X[~drop], xyz[more]])))
    out += [Nodes(d, e, name[ids[more]], xyz[more]) for (d, e), more in add.items()]
    return out


def unnamed(w: Whole) -> str:
    """"" when every element of the file names nodes the file holds; else what does not, in words."""
    have = np.zeros(max([len(w.row), *(int(b.rows[:, 1:].max()) + 1 for b in w.msh.elements if len(b.rows))]), bool)
    have[w.ids] = True
    lost = {d: sum(int(np.count_nonzero(~have[b.rows[:, 1:]].all(axis=1))) for b in w.msh.elements if b.dim == d)
            for d in range(4)}
    said = [f"{n:,} {what}" for d, what in enumerate(("corner points", "edge lines", "surface triangles", "elements"))
            if (n := lost[d])]
    return f"{', '.join(said)} name nodes that are gone" if said else ""


def closed(w: Whole, base: Whole | None = None) -> str:
    """"" when the whole mesh is closed: every element face is on two elements, or on one and on the part's surface;
    else what is not, in words. `base`: the mesh the change was made on, whose own faults are not the change's (one
    triangle between two parts that only touch would refuse every fix anywhere on an assembly)."""
    bad = _misjoined(w)
    if base is not None and any(len(b) for b in bad):
        bad = [np.setdiff1d(b, a) for b, a in zip(bad, _misjoined(base), strict=True)]
    many, open_, bare = (len(b) for b in bad)
    return " and ".join(s for n, s in ((many, f"{many:,} face(s) lie on three elements"),
                                       (open_, f"{open_:,} element face(s) inside the part meet no other element"),
                                       (bare, f"{bare:,} surface triangle(s) are on no element")) if n)


def _misjoined(w: Whole) -> list[np.ndarray]:
    """The faces, by key, on more than two elements; on one and not on the surface; on the surface and on no element."""
    fk = np.sort(_keys(w.conn[:, :4][:, RT.TET_FACES].reshape(-1, 3)))
    same = fk[1:] == fk[:-1]
    twin = np.zeros(len(fk), bool)
    twin[1:] |= same
    twin[:-1] |= same
    surface = np.unique(_keys(w.tri))
    lone = fk[~twin]
    at = np.minimum(np.searchsorted(fk, surface), len(fk) - 1)
    return [np.unique(fk[2:][same[1:] & same[:-1]]), lone[~np.isin(lone, surface)], surface[fk[at] != surface]]
