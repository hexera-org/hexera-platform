"""EVERY WALL OF THE HEX CORE IS CHECKED BEFORE IT IS WRITTEN (Areen, 22 Dec: a step that fails stops the build there): the
functions that write a wall are read from the code itself, and each is made to make one that is open, folded or crosses
itself. It must stop, say where and how many, and leave no wall behind for the steps after it."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import internal_mesh as IM
from meshpipeline.engines.bodyfit import internal_plan as IP
from meshpipeline.engines.bodyfit import wall_spot as WS

gmsh = pytest.importorskip("gmsh")

#: these write a wall that already passed: the checked wall inside a part as a triangle file for the hexahedra, and the
#: menders of a wall that stands (each puts the wall it found back when its own is no better)
NOT_MAKERS = {"core_surface", "floor_contact", "floor_wedge", "fold_mend", "mend"}
KINDS = {"open": "open_edges", "fold": "folded", "cross": "crossing"}


def _writers() -> set[str]:
    """The functions of the hex core that write its wall files."""
    out = set()
    for f in sorted(Path(BM.__file__).parent.glob("*.py")):
        for fn in [n for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.FunctionDef)]:
            for c in [n for n in ast.walk(fn) if isinstance(n, ast.Call)]:
                name = getattr(c.func, "attr", getattr(c.func, "id", ""))
                said = {getattr(n, "attr", getattr(n, "id", "")) for a in c.args for n in ast.walk(a)}
                if name in ("write", "_write_stl", "write_stl_binary", "copyfile", "copy2", "write_bytes") \
                        and said & {"SURFACE_STL", "SURFACE_MSH"}:
                    out.add(fn.name)
    return out


# ------------------------------------------------------------------------------- the damage
def _hurt(X: np.ndarray, T: np.ndarray, how: str, whole: np.ndarray | None = None) -> tuple[np.ndarray, int | None, int | None]:
    """(points, the node moved, the triangle taken out) of a wall that is `how` at one place: a node in the middle of a flat
    stretch of it pushed through the far side of the whole wall (its points), or laid over its neighbours."""
    P = X[T]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    n /= np.linalg.norm(n, axis=1)[:, None]
    flat = {}
    for v in np.unique(T):
        k = np.flatnonzero((T == v).any(axis=1))
        if len(k) >= 5 and np.abs(n[k] @ n[k[0]]).min() > 0.9999:
            flat[int(v)] = k
    away = {v: min(np.linalg.norm(X[v] - X[w]) for w in np.unique(T) if int(w) not in flat) for v in flat}
    v = max(away, key=away.get)
    k = flat[v]
    if how == "open":
        return X, None, int(k[0])
    X = X.copy()
    ring = [int(w) for w in np.unique(T[k]) if w != v]
    if how == "fold":
        X[v] = X[ring[0]] + 0.4 * (X[ring[0]] - X[v])
    else:
        span = X[np.unique(T)] if whole is None else whole
        reach = np.linalg.norm(np.ptp(span, axis=0))
        inward = 1.0 if ((span.mean(axis=0) - X[v]) @ n[k[0]]) > 0 else -1.0
        X[v] = X[v] + inward * reach * n[k[0]] + 0.01 * (X[ring[0]] - X[v])
    return X, v, None


def _hurt_model(faces: list[int], how: str) -> None:
    """The same in the mesh gmsh holds, on the largest upright one of these faces (under a body on the ground there is no
    wall to go through)."""
    X, _T = BM._wall_mesh(gmsh, None)
    upright = [f for f in faces if np.ptp(gmsh.model.getBoundingBox(2, f)[2::3]) > 1.0]
    s = max(upright, key=lambda f: len(gmsh.model.mesh.getNodes(2, f)[0]))
    els, on = gmsh.model.mesh.getElementsByType(2, s)
    Y, node, gone = _hurt(X, np.asarray(on, np.int64).reshape(-1, 3), how, X[np.unique(BM._wall_mesh(gmsh, faces)[1])])
    if gone is not None:
        gmsh.model.mesh.removeElements(2, s, [int(els[gone])])
    else:
        gmsh.model.mesh.setNode(node, Y[node].tolist(), [])


# ------------------------------------------------------------------------------- the makers
def _body(ws: Path, *lo_size: float) -> None:
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(*lo_size)
        gmsh.model.occ.synchronize()
        gmsh.write(str(ws / "body.step"))
    finally:
        gmsh.finalize()


OUTSIDE = {"wall_m": 0.004, "min_m": 0.0005, "far_m": 0.5, "wall_name": "body", "curvature_points": 12}


def _outside(ws: Path, monkeypatch, how: str, **more) -> tuple[int, dict, Path]:
    _body(ws, 0, 0, -5 if more else 0, 40, 30, 20)
    real = BM._mesh_wall

    def hurt(g, spec, rec, wall):
        real(g, spec, rec, wall)
        if how:
            _hurt_model(wall or [s for _d, s in g.model.getEntities(2)], how)
    monkeypatch.setattr(BM, "_mesh_wall", hurt)
    rec: dict = {}
    return BM.surface(ws, {**OUTSIDE, **more}, {"file": "body.step", "to_metres": 0.001}, rec), rec, ws / BM.SURFACE_STL


def _on_the_ground(ws: Path, monkeypatch, how: str) -> tuple[int, dict, Path]:
    return _outside(ws, monkeypatch, how, ground={"name": "ground", "axis": 2, "side": "min", "at_m": 0.0}, flow_axis=0,
                    domain_min=[-0.1, -0.1, 0.0], domain_max=[0.14, 0.13, 0.1], far_m=0.03, growth_rate=0.3)


def _inside(ws: Path, monkeypatch, how: str) -> tuple[int, dict, Path]:
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 0.1, 0.05, 0.05)
        gmsh.model.occ.synchronize()
        gmsh.write(str(ws / "bodyfit_fluid.brep"))
    finally:
        gmsh.finalize()
    (ws / "bodyfit_fluid.json").write_text(json.dumps({"caps": [
        {"name": "inlet", "role": "inlet", "face_centroids": [[0.0, 0.025, 0.025]]},
        {"name": "outlet", "role": "outlet", "face_centroids": [[0.1, 0.025, 0.025]]}]}))
    P = np.array([[0.05, 0.0, 0.025], [0.05, 0.05, 0.025], [0.05, 0.025, 0.0], [0.05, 0.025, 0.05]])
    IP.write_sizes(ws / IP.SIZE_FILE, P, np.full(len(P), 0.01))
    (ws / IM.SURFACE_MSH).write_text("the wall of a build before")
    real = IM._mesh_wall

    def hurt(g, rec, what):
        real(g, rec, what)
        if how:
            _hurt_model([s for _d, s in g.model.getEntities(2)], how)
    monkeypatch.setattr(IM, "_mesh_wall", hurt)
    rec: dict = {}
    spec = {"wall_name": "wall", "size_file": IP.SIZE_FILE, "min_m": 0.005, "max_m": 0.02, "layers": 0,
            "interior_point": [0.05, 0.025, 0.025]}
    return IM.surface(ws, spec, rec), rec, ws / IM.SURFACE_MSH


def _box_grid(n: int = 8, size: float = 10.0) -> tuple[np.ndarray, np.ndarray]:
    """A closed box (mm) of n x n squares a side, outward."""
    pts, tris = [], []
    for d in range(3):
        for side in (0, 1):
            a, b = [e for e in range(3) if e != d]
            for i in range(n):
                for j in range(n):
                    q = np.zeros((4, 3))
                    q[:, d] = side * size
                    q[:, a] = np.array([i, i + 1, i + 1, i]) * size / n
                    q[:, b] = np.array([j, j, j + 1, j + 1]) * size / n
                    if (d == 1) == bool(side):
                        q = q[::-1]
                    k = len(pts)
                    pts += q.tolist()
                    tris += [[k, k + 1, k + 2], [k, k + 2, k + 3]]
    V, inv = np.unique(np.round(np.array(pts), 9), axis=0, return_inverse=True)
    return V, inv.reshape(-1)[np.array(tris)]


def _hurt_triangles(V: np.ndarray, F: np.ndarray, how: str) -> tuple[np.ndarray, np.ndarray]:
    if not how:
        return V, F
    W, _node, gone = _hurt(V, F, how)
    return W, F if gone is None else np.delete(F, gone, axis=0)


def _inside_from_triangles(ws: Path, monkeypatch, how: str) -> tuple[int, dict, Path]:
    from meshpipeline.cad.alpha_wrap import gate as G
    from meshpipeline.cad.alpha_wrap import remesh as RM
    from meshpipeline.cad.stl_io import write_stl_solids
    V, F = _box_grid()
    x = V[F].mean(axis=1)[:, 0]
    write_stl_solids(ws / "fluid_boundary.stl", {
        "wall": (V[F[(x > 1e-6) & (x < 10 - 1e-6)]] / 1000.0).tolist(), "inlet": (V[F[x <= 1e-6]] / 1000.0).tolist(),
        "outlet": (V[F[x >= 10 - 1e-6]] / 1000.0).tolist()})
    IP.write_sizes(ws / IP.SIZE_FILE, V / 1000.0, np.full(len(V), 0.00125))
    monkeypatch.setattr(RM, "remesh", lambda V_, F_, *a, patch=None, **k: (V_, F_, {"patch_labels": patch}))
    monkeypatch.setattr(IM, "put_back", lambda W, *a, **k: (W, {}))
    monkeypatch.setattr(G, "gate", lambda W, WF, **k: (*_hurt_triangles(W, WF, how), {}))
    if how == "fold":
        monkeypatch.setattr(G, "handed_on", lambda ck: True)            # (flat folds alone go on past the gate's checks)
    rec: dict = {}
    spec = {"wall_name": "wall", "size_file": IP.SIZE_FILE, "min_m": 0.001, "max_m": 0.002, "layers": 0,
            "triangle_wall": True, "ports": [{"name": "inlet"}, {"name": "outlet"}]}
    return IM.surface(ws, spec, rec), rec, ws / IM.SURFACE_MSH


#: a wall-writing function of the hex core -> how its wall is made here
MAKERS = {"_checked_wall": _outside, "_surface_grounded": _on_the_ground, "surface": _inside,
          "surface_from_wrap": _inside_from_triangles, "wrap": None}


def test_every_function_that_writes_a_wall_is_held_to_the_check():
    assert _writers() - NOT_MAKERS == set(MAKERS), "a new maker of a wall: give it a row here, so that its wall is checked too"


@pytest.mark.parametrize("maker", [m for m in MAKERS if MAKERS[m]])
def test_a_sound_wall_is_written(maker, tmp_path, monkeypatch):
    rc, rec, wall = MAKERS[maker](tmp_path, monkeypatch, "")
    assert rc == 0 and wall.stat().st_size > 1000 and "spot" not in rec, rec


@pytest.mark.parametrize("how", KINDS)
@pytest.mark.parametrize("maker", [m for m in MAKERS if MAKERS[m]])
def test_a_broken_wall_stops_there_and_is_not_written(maker, how, tmp_path, monkeypatch):
    rc, rec, wall = MAKERS[maker](tmp_path, monkeypatch, how)
    assert rc != 0 and not wall.exists()
    spot = rec.get("spot") or WS.from_record(rec)
    assert spot["kind"] == KINDS[how] and spot["places"], spot
    how_many = ("crossing_triangles", "folded_edges", "open_edges", "non_manifold_edges")
    assert any(int(rec.get(k) or 0) for k in how_many) or any(ch.isdigit() for ch in spot["why"]), spot
    # only what was measured: no cause, no advice, nothing about what is done next
    for guess in ("touch", "pass through", "steps aside", "wrap", "try", "no tetrahed"):
        assert guess not in spot["why"], spot["why"]


@pytest.mark.parametrize("how", ["open", "cross"])
def test_a_wrapped_wall_is_handed_on_only_when_it_is_sound(how, tmp_path, monkeypatch):
    """The wrap writes the wall its own stage hands it, and that one hands on none that is open or crosses itself."""
    from meshpipeline.cad.alpha_wrap import gate as G
    from meshpipeline.cad.alpha_wrap import remesh as RM
    from meshpipeline.cad.alpha_wrap import stage as ST
    V, F = _hurt_triangles(*_box_grid(), how)
    monkeypatch.setattr(RM, "remesh", lambda *a, **k: (V.copy(), F.copy(), {}))

    class Refused(Exception):
        pass

    def refuse(why, extra=None, *, by_clock=False):
        raise Refused(why)
    try:
        ST._clean_wall({}, tmp_path, V, F, None, V[F], np.ones(len(F), bool), fl=None, offset=0.01, thin_floor=0.1, ridge_deg=None,
                       step=lambda name, t: t, refuse=refuse, t=0.0, hmax=2.0, hmin=0.1, budget=None, lift_target=False,
                       early=None, timeout_s=600.0, last=True)
    except Refused:
        assert not (tmp_path / ST.WALL_FILE).exists()
        return
    from meshpipeline.cad.alpha_wrap.mesh_ops import read_stl, weld
    ck = G.checks(*weld(read_stl(tmp_path / ST.WALL_FILE), tol=1e-6), several=True)
    assert not ck["open_edges"] and not ck["shared_edges"] and not ck["crossing_triangles"], ck
