# Responsibility: Small parts in the formats the real endpoints serve, for the stage pictures' browser tests: the check's
#   skin (geometry check skin.json, metres), its findings (cad/edge_health, metres), the repair's surfaces, a build's
#   /surface payload with its quality fields (render/viewer_pack shapes) and its section.bin (engines/fea_section.pack),
#   and the build graph that names them (application/build_graph: nodes with views=[{kind, url}]).
# Owns: six cases - a thin shell, a long tube, a 9-body assembly, a CFD case in its far-field box, a hex-core part and a
#   family of three - built from mapped hexahedral blocks (split into tetrahedra for a tet build), measured for real
#   (each drawn face's element shape is computed from the face itself, never typed in).
# Boundaries: test data only; nothing ships. The payloads go to the page through the test, never through the app.
from __future__ import annotations

import base64
import gzip
import itertools
import math
from pathlib import Path

import numpy as np

from meshpipeline.engines import fea_section

M = 1e-3                                    # mm -> m: the check's skin and a delivered mesh are in metres
#: the six Freudenthal tetrahedra of a hexahedron (corners as (i, j, k) bits), all along the 000-111 diagonal so the
#: split of neighbouring blocks matches face for face
_KUHN = []
for perm in itertools.permutations(range(3)):
    path, c = [(0, 0, 0)], [0, 0, 0]
    for a in perm:
        c = c.copy()
        c[a] = 1
        path.append(tuple(c))
    _KUHN.append(path)
#: a hexahedron's corners in VTK order, as (i, j, k) bits
_HEX = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
_HEX_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 4, 7, 3)]
_TET_FACES = fea_section.FACES if hasattr(fea_section, "FACES") else [[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]]


def _b64(a, dt) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=dt).tobytes()).decode("ascii")


# ------------------------------------------------------------------------------------------------------- the blocks
class Body:
    """One solid: points (mm), its hexahedra and their tetrahedra."""

    def __init__(self, pts, hexes):
        self.pts = np.asarray(pts, float)
        self.hexes = np.asarray(hexes, int)

    @property
    def tets(self) -> np.ndarray:
        idx = {c: i for i, c in enumerate(_HEX)}
        return np.concatenate([self.hexes[:, [idx[c] for c in path]] for path in _KUHN])


def block(f, n, jitter=0.0, seed=0) -> Body:
    """A mapped block: f maps (u, v, w) arrays in [0, 1] to x, y, z (mm); n = cells along u, v, w. `jitter` moves the
    inner grid lines by up to that share of a cell, so the elements vary as a real mesh's do."""
    ni, nj, nk = n
    rng = np.random.default_rng(seed)
    u, v, w = np.meshgrid(np.linspace(0, 1, ni + 1), np.linspace(0, 1, nj + 1), np.linspace(0, 1, nk + 1),
                          indexing="ij")
    for a, m in ((u, ni), (v, nj), (w, nk)):
        inner = (a > 1e-9) & (a < 1 - 1e-9)
        a[inner] += rng.uniform(-jitter, jitter, inner.sum()) / m
    x, y, z = f(u.ravel(), v.ravel(), w.ravel())
    pts = np.stack([x, y, z], 1)
    nid = np.arange(len(pts)).reshape(ni + 1, nj + 1, nk + 1)
    hexes = np.stack([nid[di:ni + di, dj:nj + dj, dk:nk + dk].ravel() for di, dj, dk in _HEX], 1)
    return weld(Body(pts, hexes))


def weld(b: Body, tol=1e-6) -> Body:
    """Shared corners as one point (a tube's seam, two blocks that touch)."""
    key = np.round(b.pts / tol).astype(np.int64)
    _u, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return Body(b.pts[first], inv.ravel()[b.hexes])


def box(x0, x1, y0, y1, z0, z1, n, **kw) -> Body:
    return block(lambda u, v, w: (x0 + (x1 - x0) * u, y0 + (y1 - y0) * v, z0 + (z1 - z0) * w), n, **kw)


def join(*bodies: Body) -> Body:
    """Blocks that touch, as one solid."""
    pts, hexes, off = [], [], 0
    for b in bodies:
        pts.append(b.pts)
        hexes.append(b.hexes + off)
        off += len(b.pts)
    return weld(Body(np.concatenate(pts), np.concatenate(hexes)))


def boundary(pts, cells, local_faces):
    """The faces used by one cell only, turned outward: [(point ids...)]"""
    faces = np.concatenate([cells[:, list(f)] for f in local_faces])
    owner = np.tile(np.arange(len(cells)), len(local_faces))
    key = np.sort(faces, axis=1)
    _u, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    once = cnt[inv.ravel()] == 1
    faces, owner = faces[once], owner[once]
    p = pts[faces]
    nrm = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    inside = pts[cells[owner]].mean(1) - p.mean(1)
    flip = (nrm * inside).sum(1) > 0
    faces[flip] = faces[flip][:, ::-1]
    return faces


def tri_shape(pts, tri) -> np.ndarray:
    """A triangle's shape, 1 for an equilateral one: 4 sqrt(3) area / (sum of squared edges)."""
    p = pts[tri]
    a = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    l2 = sum(((p[:, (i + 1) % 3] - p[:, i]) ** 2).sum(1) for i in range(3))
    return 4 * math.sqrt(3) * a / np.maximum(l2, 1e-30)


def quad_shape(pts, quad) -> np.ndarray:
    """A quadrilateral's scaled Jacobian: the smallest corner sine, against the face's mean normal."""
    p = pts[quad]
    nrm = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-30)
    worst = np.full(len(quad), 1.0)
    for i in range(4):
        a, b = p[:, (i + 1) % 4] - p[:, i], p[:, (i + 3) % 4] - p[:, i]
        s = (np.cross(a, b) * nrm).sum(1) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-30)
        worst = np.minimum(worst, s)
    return worst


def tet_shape(pts, tets) -> np.ndarray:
    """A tetrahedron's shape, 1 for a regular one: 6 sqrt(2) volume / (rms edge)^3."""
    p = pts[tets]
    v = np.abs(np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), p[:, 3] - p[:, 0])) / 6
    l2 = sum(((p[:, b] - p[:, a]) ** 2).sum(1) for a, b in itertools.combinations(range(4), 2)) / 6
    return 6 * math.sqrt(2) * v / np.maximum(l2 ** 1.5, 1e-30)


def sharp_edges(pts, tri, deg=35.0):
    """The edges where two faces meet at more than `deg` degrees, and the open rims: [(a, b)]."""
    p = pts[tri]
    nrm = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-30)
    edges = {}
    for t, f in enumerate(tri):
        for i in range(3):
            k = tuple(sorted((int(f[i]), int(f[(i + 1) % 3]))))
            edges.setdefault(k, []).append(t)
    out = []
    cos = math.cos(math.radians(deg))
    for k, ts in edges.items():
        if len(ts) != 2 or float(np.dot(nrm[ts[0]], nrm[ts[1]])) < cos:
            out.append(k)
    return np.asarray(out, int).reshape(-1, 2)


def _compact(pts, faces):
    used, local = np.unique(faces.ravel(), return_inverse=True)
    return pts[used], local.reshape(faces.shape)


def _polys(faces) -> np.ndarray:
    n = faces.shape[1]
    return np.concatenate([np.full((len(faces), 1), n), faces], 1).ravel()


# ------------------------------------------------------------------------------------------------------- the payloads
def skin_payload(bodies: list[Body]) -> dict:
    """The geometry check's skin.json: one patch ("skin"), its sharp edges, in metres."""
    pts, tris = [], []
    off = 0
    for b in bodies:
        tri = boundary(b.pts, b.tets, _TET_FACES)
        q, t = _compact(b.pts, tri)
        pts.append(q)
        tris.append(t + off)
        off += len(q)
    P, T = np.concatenate(pts), np.concatenate(tris)
    E = sharp_edges(P, T)
    return {"kind": "skin", "mesh_units": "m", "is_mesh": False, "cell_count": 0,
            "patches": [{"name": "skin", "type": "", "face_count": len(bodies), "tri_count": int(len(T)),
                         "points_b64": _b64(P * M, "<f4"), "polys_b64": _b64(_polys(T), "<u4")}],
            "edges": {"points_b64": _b64(P * M, "<f4"), "lines_b64": _b64(_polys(E), "<u4"), "count": int(len(E))}}


def findings_payload(skin_bodies: list[Body], n_open=24, seed=1) -> dict:
    """cad/edge_health's object: a run of open edges and a few spots the check named, on the part's own edges."""
    b = skin_bodies[0]
    tri = boundary(b.pts, b.tets, _TET_FACES)
    P, T = _compact(b.pts, tri)
    E = sharp_edges(P, T)
    rng = np.random.default_rng(seed)
    pick = E[rng.choice(len(E), size=min(n_open, len(E)), replace=False)]
    cls = np.ones(len(pick), np.uint8)
    cls[: len(pick) // 4] = 2                                     # a quarter branching
    spots = [{"at_m": (P[e[0]] * M).tolist(), "words": "a short edge"} for e in pick[:3]]
    return {"version": 1, "rule": "fixture", "units": "m", "basis": "cad",
            "counts": {"open": int((cls == 1).sum()), "shared": int(len(E)), "branching": int((cls == 2).sum()),
                       "loose_faces": 0, "check_spots": len(spots)}, "place_scale": 1.0,
            "edges": {"points_b64": _b64(P * M, "<f4"), "lines_b64": _b64(_polys(pick), "<u4"),
                      "class_b64": _b64(cls, "u1"), "count": int(len(pick))},
            "spots": spots, "seconds": 0.4}


def repair_payload(bodies: list[Body]) -> dict:
    """api/v1 repair surfaces: the part before and after (the after one a touch smaller: a defeatured edge)."""
    def skin(bs, shrink=1.0):
        s = skin_payload([Body(b.pts * shrink, b.hexes) for b in bs])
        p = s["patches"][0]
        return {"kind": "skin", "mesh_units": "m", "is_mesh": False, "rescaled_by": 1.0, "faces": 1,
                "triangles": p["tri_count"], "decimated": False,
                "patches": [{k: p[k] for k in ("name", "type", "face_count", "tri_count", "points_b64", "polys_b64")}]}
    return {"job_id": "fixture", "version": 1, "original": skin(bodies), "repaired": skin(bodies, 0.995),
            "pins": [], "deviation": {"by_face": {}, "max_mm": 0.2, "allowed_mm": 0.5, "measured": True}}


SHAPE = {"label": "Element shape", "unit": "", "limit": 0.1, "low": True, "best": 1.0, "floor": 0.0, "family": "shape"}


def surface_payload(bodies: list[Body], *, quads=False, names=None, domain=None, build=1) -> dict:
    """A build's /surface: a patch per body (Part_k_Face_1 for an assembly), triangles of the tetrahedra or quads of
    the hexahedra, each face's element shape measured; `domain` [x0,x1,y0,y1,z0,z1] adds a flow case's far-field box
    as inlet / outlet / farfield patches (type set as the manifest's patch roles do)."""
    patches, qf, lo, hi = [], {}, 1.0, 0.0
    for i, b in enumerate(bodies):
        faces = boundary(b.pts, b.hexes, _HEX_FACES) if quads else boundary(b.pts, b.tets, _TET_FACES)
        P, F = _compact(b.pts, faces)
        shape = quad_shape(P, F) if quads else tri_shape(P, F)
        lo, hi = min(lo, float(shape.min())), max(hi, float(shape.max()))
        name = (names or [])[i] if names else (f"Part_{i + 1}_Face_1" if len(bodies) > 1 else "Face_1")
        patches.append({"name": name, "type": "wall", "face_count": int(len(F)),
                        "points_b64": _b64(P * M, "<f4"), "polys_b64": _b64(_polys(F), "<u4")})
        qf[name] = {"scaled_jacobian_b64": _b64(shape, "<f4")}
    if domain is not None:
        x0, x1, y0, y1, z0, z1 = domain
        sides = {"inlet": [(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0)],
                 "outlet": [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)],
                 "farfield": [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1),
                              (x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0),
                              (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0),
                              (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]}
        for name, corners in sides.items():
            P = np.asarray(corners, float)
            F = np.arange(len(P)).reshape(-1, 4)
            patches.append({"name": name, "type": "farfield" if name == "farfield" else name,
                            "face_count": int(len(F)), "points_b64": _b64(P * M, "<f4"),
                            "polys_b64": _b64(_polys(F), "<u4")})
    cells = sum(len(b.hexes) if quads else len(b.tets) for b in bodies)
    return {"job_id": f"fixture-{build}", "build": build, "kind": "polymesh" if quads else "stl", "mesh_units": "m",
            "is_mesh": True, "cell_count": int(cells), "patches": patches,
            "quality_fields": {"basis": "faces", "metrics": {"scaled_jacobian": {**SHAPE, "min": lo, "max": hi}},
                               "patches": qf}}


def section_bytes(bodies: list[Body]) -> bytes:
    """engines/fea_section's file as the browser reads it (the endpoint serves it gzip-encoded: fetch unzips it)."""
    pts, tets, patches, off = [], [], [], 0
    for i, b in enumerate(bodies):
        t = b.tets
        pts.append(b.pts * M)
        tets.append(t + off)
        tri = boundary(b.pts, t, _TET_FACES)
        patches.append((f"Part_{i + 1}_Face_1" if len(bodies) > 1 else "Face_1", (tri + off).tolist()))
        off += len(b.pts)
    P, T = np.concatenate(pts), np.concatenate(tets)
    blob = fea_section.pack(P, T, patches, {"scaled_jacobian": tet_shape(P, T)})
    return gzip.decompress(blob)


# ---------------------------------------------------------------------------------------------------------- the parts
def thin_shell() -> list[Body]:
    """A curved panel, 574 x 300 x 121 mm, 2 mm thick: a shell part (bonnet, door skin)."""
    def f(u, v, w):
        t, r = (u - 0.5) * 1.6, 400 + 2 * w
        return r * np.sin(t), 300 * v, r * np.cos(t) - 400
    return [block(f, (60, 30, 1), jitter=0.3, seed=1)]


def long_tube() -> list[Body]:
    """A pipe 600 mm long, 20 mm across, 1.5 mm wall."""
    def f(u, v, w):
        t, r = 2 * math.pi * u, 8.5 + 1.5 * w
        return 600 * v, r * np.cos(t), r * np.sin(t)
    return [block(f, (32, 64, 1), jitter=0.25, seed=2)]


def _post(cx, cy, z0, r, h, seed):
    """A round post: a square block mapped onto a disc."""
    def f(u, v, w):
        a, b = 2 * u - 1, 2 * v - 1
        return (cx + r * a * np.sqrt(1 - b * b / 2), cy + r * b * np.sqrt(1 - a * a / 2), z0 + h * w)
    return block(f, (6, 6, 5), jitter=0.2, seed=seed)


def assembly_9() -> list[Body]:
    """Nine bodies: a base plate, four posts, two ribs, a cover block and a pipe."""
    def pipe(u, v, w):
        t, r = 2 * math.pi * u, 10 + 3 * w
        return 40 + 220 * v, 100 + r * np.cos(t), 95 + r * np.sin(t)
    return [box(0, 300, 0, 200, 0, 12, (15, 10, 2), jitter=0.2, seed=3),
            _post(30, 30, 12, 12, 70, 4), _post(270, 30, 12, 12, 70, 5),
            _post(30, 170, 12, 12, 70, 6), _post(270, 170, 12, 12, 70, 7),
            box(60, 240, 46, 52, 12, 60, (12, 1, 4), jitter=0.2, seed=8),
            box(60, 240, 148, 154, 12, 60, (12, 1, 4), jitter=0.2, seed=9),
            box(0, 300, 0, 200, 82, 92, (15, 10, 1), jitter=0.2, seed=10),
            block(pipe, (16, 14, 1), jitter=0.2, seed=11)]


def wing() -> list[Body]:
    """A wing section, 120 mm chord, 300 mm span, a 12% thick profile: the body of a flow case."""
    def f(u, v, w):
        x = 120 * u
        t = 0.6 * 120 * 0.12 * (0.2969 * np.sqrt(np.maximum(u, 1e-9)) - 0.126 * u - 0.3516 * u ** 2
                                + 0.2843 * u ** 3 - 0.1036 * u ** 4) + 0.4
        return x, (2 * v - 1) * t, 300 * w
    return [block(f, (40, 2, 30), jitter=0.0)]


WING_DOMAIN = [-600.0, 1800.0, -700.0, 700.0, 0.0, 900.0]


def l_bracket(cells=1.0, seed=12) -> list[Body]:
    """An L-bracket, 200 x 100 x 100 mm with 12 mm walls: one solid of two blocks. `cells` scales the element count."""
    n = lambda k: max(1, int(round(k * cells)))            # noqa: E731
    return [join(box(0, 200, 0, 100, 0, 12, (n(20), n(10), n(2)), jitter=0.25, seed=seed),
                 box(0, 200, 88, 100, 12, 100, (n(20), n(2), n(9)), jitter=0.25, seed=seed + 1))]


# ----------------------------------------------------------------------------------------------------------- the graphs
def _node(nid, kind, label, status="done", **kw):
    return {"id": nid, "kind": kind, "label": label, "status": status, **kw}


def graph(case: str, *, live=False, number=1, mesh=True, cfd=False, repair=True, section=True):
    """A build graph as GET /parts/{sid}/builds/{n}/graph serves it, its views pointing at this case's payloads."""
    u = lambda name: f"/fixture/{case}/{name}"           # noqa: E731
    done = "running" if live else "done"
    nodes = [_node("cad", "cad", "CAD in", tool={"name": "OpenCASCADE", "version": "7.8.1"},
                   views=[{"kind": "cad_skin", "url": u("skin.json")}]),
             _node("check", "check", "Check", tool={"name": "Hexera"},
                   views=[{"kind": "findings", "url": u("edge-health.json")}])]
    if repair:
        nodes.append(_node("repair", "repair", "Repair", views=[{"kind": "repair_surfaces", "url": u("repair.json")}]))
    else:
        nodes.append(_node("repair", "repair", "Repair", "skipped", skipped="repair off"))
    surf = [{"kind": "surface_mesh", "url": u("surface.json")}] if mesh else []
    nodes.append(_node("surface", "surface", "Surface mesh", build="b1", views=surf))
    if cfd:
        nodes.append(_node("far_field", "far_field", "Far field", build="b1"))
    vol = [{"kind": "section", "url": u("section.bin")}] if (mesh and section and not live) else []
    nodes.append(_node("volume", "volume", "Volume mesh", done, build="b1", **({"views": vol} if vol else {})))
    if cfd:
        nodes.append(_node("layers", "layers", "Layers", done, build="b1"))
    if not live:
        nodes.append(_node("quality", "quality", "Quality", build="b1",
                           views=[{"kind": "quality_colours", "url": u("surface.json")}] if mesh else []))
        nodes.append(_node("review", "review", "Opus review", build="b1"))
        nodes.append(_node("export", "export", "Export", build="b1"))
    for n in nodes:
        if not n.get("views"):
            n.pop("views", None)
    return {"build": number, "status": "building" if live else "passed", "live": live, "nodes": nodes, "edges": []}


def case(name: str) -> dict:
    """One case's graph and every payload it names: {graph, files: {url: json | bytes}}."""
    if name == "family":
        return family()
    spec = {"thin_shell": (thin_shell, {}), "long_tube": (long_tube, {}), "assembly_9": (assembly_9, {}),
            "cfd_case": (wing, {"cfd": True}), "hex_core": (lambda: l_bracket(), {"quads": True}),
            "running": (thin_shell, {"live": True})}[name]
    bodies = spec[0]()
    o = spec[1]
    files = {f"/fixture/{name}/skin.json": skin_payload(bodies),
             f"/fixture/{name}/edge-health.json": findings_payload(bodies),
             f"/fixture/{name}/repair.json": repair_payload(bodies),
             f"/fixture/{name}/surface.json": surface_payload(
                 bodies, quads=o.get("quads", False) or o.get("cfd", False),
                 domain=WING_DOMAIN if o.get("cfd") else None)}
    tets = not (o.get("quads") or o.get("cfd"))
    if tets and not o.get("live"):
        files[f"/fixture/{name}/section.bin"] = section_bytes(bodies)
    g = graph(name, live=o.get("live", False), cfd=o.get("cfd", False), section=tets,
              repair=name in ("thin_shell", "running"))
    if o.get("live"):
        # the server never names a mesh view while a build runs; this one does, to prove the pictures keep the rule
        # on their own
        for n in g["nodes"]:
            if n["id"] == "surface":
                n["views"] = [{"kind": "surface_mesh", "url": f"/fixture/{name}/surface.json"}]
    return {"graph": g, "files": files}


def family() -> dict:
    """A family of three (coarse, medium, fine L-brackets), medium still running: the family's canvas (family_of) and
    each member's own graph."""
    files, members = {}, {}
    runs = []
    for k, (slot, cells, status) in enumerate((("Coarse", 0.6, "passed"), ("Medium", 1.0, "building"),
                                                ("Fine", 1.6, "passed"))):
        number = 11 + k
        name = f"family_{number}"
        bodies = l_bracket(cells, seed=20)
        live = status == "building"
        files[f"/fixture/{name}/skin.json"] = skin_payload(l_bracket(1.0, seed=20))
        files[f"/fixture/{name}/edge-health.json"] = findings_payload(bodies)
        if not live:
            files[f"/fixture/{name}/surface.json"] = surface_payload(bodies, build=number)
            files[f"/fixture/{name}/section.bin"] = section_bytes(bodies)
        members[number] = graph(name, live=live, number=number, repair=False)
        runs.append({"number": number, "status": status, "slot": k, "slot_name": slot})
    fam_nodes = []
    for nid in ("cad", "check", "repair", "surface", "volume", "quality", "review", "export"):
        ns = [n for g in members.values() for n in g["nodes"] if n["id"] == nid]
        fam_nodes.append({"id": nid, "kind": ns[0]["kind"], "label": ns[0]["label"],
                          "finished": {"n": sum(n["status"] in ("done", "skipped") for n in ns), "of": 3}})
    return {"graph": {"study": "fam1", "kind": "family", "of": 3, "nodes": fam_nodes, "runs": runs, "edges": []},
            "members": members, "files": files}


CASES = ("thin_shell", "long_tube", "assembly_9", "cfd_case", "hex_core", "running", "family")


# --------------------------------------------------------------------------------------- the ?mock=1 page's views
def mirror() -> list[Body]:
    """A side mirror's housing, 220 x 90 x 110 mm (the flow build of tests/unit/workspace/build_graph_records.py):
    rounded towards the flow, its back cut flat where the glass sits."""
    def f(u, v, w):
        nose = np.sqrt(np.clip(np.sin(0.5 * np.pi * u), 0, 1))
        return 220 * u, (2 * v - 1) * 45 * (0.25 + 0.75 * nose), 110 * (0.08 + 0.92 * nose) * w + 110 * 0.0 * u
    return [block(f, (22, 6, 10), jitter=0.1, seed=31)]


MOCK_DATA = Path(__file__).parent / "static" / "js" / "api" / "mock_data"


def mock_views() -> dict:
    """Every view the ?mock=1 page's build graphs name (build_graph.json: a bracket, build_graph_cfd.json: a mirror in
    its far-field box), url -> payload, made here as the endpoints serve them."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "records", Path(__file__).parents[2] / "unit" / "workspace" / "build_graph_records.py")
    R = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(R)
    fea, cfd = l_bracket(), mirror()
    box = R.cfd_trace()["builds"][0]["cfd"]["box_mm"]              # [x0, y0, z0, x1, y1, z1]
    out = {R.VIEWS["cad_skin"]: skin_payload(fea), R.VIEWS["findings"]: findings_payload(fea),
           R.VIEWS["surface_mesh"]: surface_payload(fea, build=3), R.VIEWS["section"]: section_bytes(fea),
           R.CFD_VIEWS["cad_skin"]: skin_payload(cfd), R.CFD_VIEWS["findings"]: findings_payload(cfd, n_open=8),
           R.CFD_VIEWS["repair_surfaces"]: repair_payload(cfd),
           R.CFD_VIEWS["surface_mesh"]: surface_payload(cfd, quads=True, build=5,
                                                        domain=[box[0], box[3], box[1], box[4], box[2], box[5]])}
    # THE LIGHT VIEWS of every round (engineer/stage_views on real volumes): the bracket's first try (coarser) and its
    # fix round, the mirror's fluid in its box with five wall layers
    light = {"b1": light_payloads(l_bracket(0.8, seed=12)), "b2": light_payloads(fea)}
    for key, url in R.VIEWS.items():
        if "@" in key:
            out[url] = light[key.split("@")[1]][url.rsplit("/", 1)[1]]
    flow = light_payloads(cfd, domain=[box[0], box[3], box[1], box[4], box[2], box[5]], layers=5)
    for key, url in R.CFD_VIEWS.items():
        if "@" in key:
            out[url] = flow[url.rsplit("/", 1)[1]]
    return out


def write_mock_views() -> None:
    """mock_data/views/: one file per view and index.json (url -> file), which mock_workspace.js answers from."""
    import json as _json
    d = MOCK_DATA / "views"
    d.mkdir(exist_ok=True)
    index = {}
    for k, (url, v) in enumerate(sorted(mock_views().items())):
        name = f"v{k}.{'bin' if isinstance(v, bytes) else 'json'}"
        (d / name).write_bytes(v if isinstance(v, bytes) else _json.dumps(v, separators=(",", ":")).encode())
        index[url] = name
    (d / "index.json").write_text(_json.dumps(index, indent=1) + "\n")



# ------------------------------------------------------------------------------------------ the light stage views
# engineer/stage_views' payloads, made by the real writer from real volumes: the cases' tetrahedra or hexahedra, and a
# flow case's fluid - the cells of five wall layers grown off the part's skin and a background grid filling its
# far-field box round them (snappyHexMesh's shape: layers on the wall, hexahedra beyond), written as an OpenFOAM
# polyMesh so the layers are counted by the product's own census.
def _oriented(pts, tets):
    """Tetrahedra turned to a positive volume (a mesher writes them so; the Kuhn split leaves half inverted)."""
    p = pts[tets]
    det = np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), p[:, 3] - p[:, 0])
    t = tets.copy()
    t[det < 0] = t[det < 0][:, [0, 2, 1, 3]]
    return t


def solid_volume(bodies: list[Body], *, quads=False):
    """A solid build's volume (engineer/stage_views.Volume): the bodies' tetrahedra, or hexahedra for a hex-core build."""
    from meshpipeline.engineer import stage_views as SV
    pts, cells, off = [], [], 0
    for b in bodies:
        pts.append(b.pts)
        cells.append((b.hexes if quads else _oriented(b.pts, b.tets)) + off)
        off += len(b.pts)
    return SV.from_cells(np.concatenate(pts), [np.concatenate(cells)])


def _vertex_normals(pts, quads):
    p = pts[quads]
    n = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    out = np.zeros_like(pts)
    for k in range(4):
        np.add.at(out, quads[:, k], n)
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-30)


def _inside(points, pts, tris):
    """Which points are inside a closed surface: rays along +x, crossings counted (odd: inside)."""
    a, b, c = pts[tris[:, 0]], pts[tris[:, 1]], pts[tris[:, 2]]
    out = np.zeros(len(points), bool)
    for s in range(0, len(points), 2000):
        q = points[s:s + 2000, None, :]
        # barycentric test in the y-z plane, then the crossing must lie ahead in x
        v0, v1, v2 = (c - a)[None, :, 1:], (b - a)[None, :, 1:], q[..., 1:] - a[None, :, 1:]
        d00 = (v0 * v0).sum(-1); d01 = (v0 * v1).sum(-1); d11 = (v1 * v1).sum(-1)
        d20 = (v2 * v0).sum(-1); d21 = (v2 * v1).sum(-1)
        den = d00 * d11 - d01 * d01
        with np.errstate(divide="ignore", invalid="ignore"):
            u = (d11 * d20 - d01 * d21) / den
            v = (d00 * d21 - d01 * d20) / den
            hit = (u >= 0) & (v >= 0) & (u + v <= 1) & (np.abs(den) > 1e-18)
            x = a[None, :, 0] + u * (c - a)[None, :, 0] + v * (b - a)[None, :, 0]
        out[s:s + 2000] = ((hit & (x > q[..., 0])).sum(1) % 2) == 1
    return out


def flow_volume(bodies: list[Body], domain, *, layers=5, first=0.6, growth=1.25, cells=26):
    """A flow build's fluid round one body, in mm: `layers` wall layers off its skin (first height `first`, growing by
    `growth`) and a background grid of the box `domain` [x0, x1, y0, y1, z0, z1], graded towards the part, its cells in
    and next to the layered part taken out. Returns (Volume, {patch: type})."""
    from meshpipeline.engineer import stage_views as SV
    b = bodies[0]
    quads = boundary(b.pts, b.hexes, _HEX_FACES)
    P, Q = _compact(b.pts, quads)
    nrm = _vertex_normals(P, Q)
    hs = np.cumsum([first * growth ** k for k in range(layers)])
    levels = [P] + [P + nrm * h for h in hs]
    LP = np.concatenate(levels)
    n = len(P)
    lay = np.concatenate([np.concatenate([Q + k * n, Q + (k + 1) * n], 1) for k in range(layers)])
    # the background grid: fine round the part, growing outward to the box
    lo, hi = P.min(0), P.max(0)
    size = float(np.linalg.norm(hi - lo)) / cells

    def axis(a0, a1, p0, p1):
        inner = np.linspace(p0 - 2 * size, p1 + 2 * size, max(2, int((p1 - p0 + 4 * size) / size)) + 1)
        left, right = [inner[0]], [inner[-1]]
        st = size
        while left[-1] - st * 1.3 > a0:
            st *= 1.3
            left.append(left[-1] - st)
        st = size
        while right[-1] + st * 1.3 < a1:
            st *= 1.3
            right.append(right[-1] + st)
        return np.concatenate([[a0], left[::-1][:-1], inner, right[1:], [a1]])
    gx, gy, gz = (axis(domain[2 * k], domain[2 * k + 1], lo[k], hi[k]) for k in range(3))
    X, Y, Z = np.meshgrid(gx, gy, gz, indexing="ij")
    GP = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    nid = np.arange(len(GP)).reshape(len(gx), len(gy), len(gz))
    nx, ny, nz = len(gx) - 1, len(gy) - 1, len(gz) - 1
    gh = np.stack([nid[di:nx + di, dj:ny + dj, dk:nz + dk].ravel() for di, dj, dk in _HEX], 1)
    cen = GP[gh].mean(1)
    # out: the cells whose centre is inside the layered part, or near its top
    top = levels[-1]
    tri = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])
    near = np.all((cen > top.min(0) - size) & (cen < top.max(0) + size), axis=1)
    out = np.zeros(len(gh), bool)
    idx = np.flatnonzero(near)
    if len(idx):
        from scipy.spatial import cKDTree
        d, _i = cKDTree(top).query(cen[idx])
        out[idx] = _inside(cen[idx], top, tri) | (d < 0.9 * size)
    gh = gh[~out]
    pts = np.concatenate([LP, GP])
    cells_all = np.concatenate([lay, gh + len(LP)])
    # the patches: the part's skin, the box's sides, and the faces between the layers and the grid (left open here)
    skin = Q
    def box_faces(k, at):
        fs = boundary(GP, gh, _HEX_FACES)
        c = GP[fs].mean(1)
        return fs[np.abs(c[:, k] - at) < 1e-6] + len(LP)
    fs = boundary(GP, gh, _HEX_FACES)
    c = GP[fs].mean(1)
    on = [np.abs(c[:, k] - domain[2 * k + s]) < 1e-6 for k in range(3) for s in (0, 1)]
    inlet, outlet = fs[on[0]], fs[on[1]]
    far = fs[on[2] | on[3] | on[4] | on[5]]
    gap_bg = fs[~np.any(on, axis=0)]
    gap_top = Q[:, ::-1] + layers * n
    groups = [("mirror", skin.tolist()), ("inlet", (inlet + len(LP)).tolist()), ("outlet", (outlet + len(LP)).tolist()),
              ("farfield", (far + len(LP)).tolist()), ("gap", np.concatenate([gap_top, gap_bg + len(LP)]).tolist())]
    v = SV.from_cells(pts, [cells_all], groups)
    gi = v.patch_names.index("gap")
    v.wall[v.patch_of == gi] = False
    return v, {"mirror": "wall", "inlet": "patch", "outlet": "patch", "farfield": "patch", "gap": "patch"}


def write_polymesh(d: Path, v, types: dict) -> Path:
    """The volume as an ascii OpenFOAM polyMesh in metres (boundary faces grouped by patch), its folder."""
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    ni, nb = v.n_internal, v.n_faces - v.n_internal
    order = np.argsort(v.patch_of, kind="stable")
    faces = list(range(ni)) + [ni + int(i) for i in order]
    names = v.patch_names

    def foam(name, cls, n, rows):
        (d / name).write_text("FoamFile\n{\n    version     2.0;\n    format      ascii;\n"
                              f"    class       {cls};\n    object      {name};\n}}\n\n{n}\n(\n" + rows + "\n)\n")
    foam("points", "vectorField", len(v.points),
         "\n".join(f"({x:.9g} {y:.9g} {z:.9g})" for x, y, z in v.points / 1000.0))
    rows = []
    for f in faces:
        ids = v.face_flat[v.face_off[f]:v.face_off[f + 1]]
        rows.append(f"{len(ids)}(" + " ".join(map(str, ids)) + ")")
    foam("faces", "faceList", len(faces), "\n".join(rows))
    foam("owner", "labelList", len(faces), "\n".join(str(int(v.owner[f])) for f in faces))
    foam("neighbour", "labelList", ni, "\n".join(map(str, v.neighbour.tolist())))
    blocks, start = [], ni
    for i, name in enumerate(names):
        k = int(np.count_nonzero(v.patch_of == i))
        blocks.append(f"    {name}\n    {{\n        type            {types.get(name, 'patch')};\n"
                      f"        nFaces          {k};\n        startFace       {start};\n    }}")
        start += k
    foam("boundary", "polyBoundaryMesh", len(names), "\n".join(blocks))
    return d


#: the light kinds each step is pictured by, in the order a node prefers them (build_graph_detail.LIGHT_KINDS)
LIGHT_KINDS = {"round_quality": ("surface", ("quality", "review", "fix")), "volume_cut": ("volume_cut", ("volume", "fix")),
               "layer_cover": ("layers", ("layers",)), "far_field_box": ("far_field", ("far_field",)),
               "round_surface": ("surface", ("surface", "fix"))}


def light_payloads(bodies: list[Body], *, quads=False, domain=None, layers=5) -> dict:
    """One build's light views as engineer/stage_views makes them, {file: payload}: a solid's from its own cells, a flow
    case's from its fluid written as a polyMesh (the layers counted by the census)."""
    import tempfile

    from meshpipeline.engineer import stage_views as SV
    if domain is None:
        return SV.payloads(solid_volume(bodies, quads=quads))
    v, types = flow_volume(bodies, domain, layers=layers)
    with tempfile.TemporaryDirectory() as tmp:
        d = write_polymesh(Path(tmp) / "constant" / "polyMesh", v, types)
        return SV.payloads(SV.from_polymesh(d), polymesh=d, asked=layers)


def add_light(graph_: dict, refs: dict) -> dict:
    """The graph's finished steps given their light views as build_graph_detail.views does: refs "<kind>@<build>"."""
    if graph_.get("live"):
        return graph_
    for n in graph_["nodes"]:
        if n.get("status") != "done" or not n.get("build"):
            continue
        for kind, (_f, owners) in LIGHT_KINDS.items():
            url = refs.get(f"{kind}@{n['build']}")
            if url and n["kind"] in owners:
                n.setdefault("views", []).append({"kind": kind, "url": url})
    return graph_


def light_case(name: str) -> dict:
    """case(name) with every finished step's light views, made from the case's own volume."""
    c = case(name)
    graphs = [(c["graph"], name)] if name != "family" else [(g, f"family_{k}") for k, g in c["members"].items()]
    cells = {11: 0.6, 12: 1.0, 13: 1.6}
    for g, key in graphs:
        if g.get("live"):
            continue
        if name == "family":
            bodies, o = l_bracket(cells[int(key.split("_")[1])], seed=20), {}
        else:
            spec = {"thin_shell": (thin_shell, {}), "long_tube": (long_tube, {}), "assembly_9": (assembly_9, {}),
                    "cfd_case": (wing, {"domain": WING_DOMAIN}), "hex_core": (lambda: l_bracket(), {"quads": True})}
            fn, o = spec[name]
            bodies = fn()
        made = light_payloads(bodies, quads=o.get("quads", False), domain=o.get("domain"))
        refs = {}
        for f, p in made.items():
            url = f"/fixture/{key}/sv/b1/{f}.json"
            c["files"][url] = p
            for kind, (file, _o) in LIGHT_KINDS.items():
                if file == f:
                    refs[f"{kind}@b1"] = url
        add_light(g, refs)
        for n in g["nodes"]:
            if n["id"] == "quality":
                n["delivered"] = True                      # (the graph marks the delivered build's last step)
    return c


if __name__ == "__main__":
    write_mock_views()
