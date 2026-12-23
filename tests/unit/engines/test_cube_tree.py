# Responsibility: The hex core's cubes made in memory (engines/bodyfit/cube_tree.py): sizes, one valid mesh with the hanging corners of smaller neighbours, which side of the wall they stand on, the carved core, the band sewn to it, and the files (engines/foam_write.py).
# Boundaries: numpy only, small parts made here; no OpenFOAM and no gmsh.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines import foam_write
from meshpipeline.engines.bodyfit import cube_tree as CT
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import hexcore_block as HB


def _ball(r: float, n: int = 24, at=(0.0, 0.0, 0.0)) -> np.ndarray:
    """A ball's surface in triangles (metres), facing out."""
    th, ph = np.linspace(0, np.pi, n + 1), np.linspace(0, 2 * np.pi, 2 * n + 1)
    T, P = np.meshgrid(th, ph, indexing="ij")
    X = np.stack([np.sin(T) * np.cos(P), np.sin(T) * np.sin(P), np.cos(T)], axis=-1) * r + np.asarray(at)
    X[0], X[-1] = X[0, 0], X[-1, 0]
    a, b, c, d = X[:-1, :-1], X[1:, :-1], X[1:, 1:], X[:-1, 1:]
    X = np.concatenate([np.stack([a, b, c], axis=2)[1 - 1:].reshape(-1, 3, 3), np.stack([a, c, d], axis=2).reshape(-1, 3, 3)])
    return X[np.linalg.norm(np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), axis=1) > 1e-12 * r * r]


def _stl(path, tris_mm: np.ndarray) -> None:
    dt = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rows = np.zeros(len(tris_mm), dt)
    rows["v"] = tris_mm
    path.write_bytes(b"\0" * 80 + np.array([len(tris_mm)], "<u4").tobytes() + rows.tobytes())


def _spec(**kw) -> dict:
    return {"wall_m": 0.02, "far_m": 0.16, "domain_min": [-1.28] * 3, "domain_max": [1.28] * 3, "layers": 0,
            "growth_rate": 0.3, "wall_name": "body", "far_name": "farfield", "inlet_name": "in", "outlet_name": "out",
            "flow_axis": 0, "flow_sign": 1, **kw}


def _sound(m: dict) -> np.ndarray:
    """The checks checkMesh makes of the numbering and the shapes; returns every cell's volume."""
    size, own, nei = m["size"], m["owner"], m["neighbour"]
    start = np.cumsum(size) - size
    n = len(nei)
    assert (own[:n] < nei).all() and (np.diff(own[:n].astype(np.int64) * m["n_cells"] + nei) > 0).all()
    assert len(np.unique(m["verts"])) == len(m["points"])
    X = m["points"][m["verts"]]
    row = np.repeat(np.arange(len(size)), size)
    mid = np.add.reduceat(X, start) / size[:, None]
    loc = np.arange(len(row)) - start[row]
    nxt = m["points"][m["verts"][start[row] + (loc + 1) % size[row]]]
    area = 0.5 * np.add.reduceat(np.cross(X - mid[row], nxt - mid[row]), start)
    closed, vol = np.zeros((m["n_cells"], 3)), np.zeros(m["n_cells"])
    np.add.at(closed, own, area)
    np.subtract.at(closed, nei, area[:n])
    flux = np.einsum("ij,ij->i", area, mid) / 3.0
    np.add.at(vol, own, flux)
    np.subtract.at(vol, nei, flux[:n])
    assert np.abs(closed).max() < 1e-9 * np.abs(area).max() + 1e-15 and (vol > 0).all()
    return vol


def _tree(spec, tris):
    core = HX.plan_core(spec)
    core["_tri_class"], core["fine_classes"], core["coarse_marks"] = np.zeros(len(tris), int), {}, []
    lo, hi = np.asarray(spec["domain_min"]), np.asarray(spec["domain_max"])
    top, smaller = HB.cube_steps(spec, core, tris, (hi - lo) / core["block_counts"])
    return core, CT.grow(lo, hi, core["block_counts"], top, smaller, HB.WallDistance(tris), core["between"])


def test_the_cubes_fill_the_box_once_and_neighbours_differ_by_one_size():
    spec, tris = _spec(), _ball(0.2)
    core, tree = _tree(spec, tris)
    m, faces, mid, edge, dist = CT.mesh_of(tree)
    vol = _sound(m)
    assert vol.sum() == pytest.approx(2.56 ** 3) and vol == pytest.approx(edge ** 3)
    a, b = m["owner"][:len(m["neighbour"])], m["neighbour"]
    assert np.abs(np.log2(edge[a] / edge[b])).max() == pytest.approx(1.0)
    assert sum(p["nFaces"] for p in faces) == len(m["owner"]) - len(b)
    # every cube the wall may pass through is the finest, and within each reach none is bigger than its size
    finest = core["cube_max_m"] / 2 ** core["levels"]
    assert edge[dist < HB.HALF_DIAGONAL * edge] == pytest.approx(finest)
    for r, lv in core["distance_levels"]:
        assert (edge[dist <= r] <= core["cube_max_m"] / 2 ** lv * (1 + 1e-9)).all()
    # `between` cubes of a size before the next: from a cube of the finest size three steps on there is none two sizes up
    assert edge.max() == pytest.approx(core["cube_max_m"]) and int(core["between"]) == 3


def test_a_box_finer_inside_an_engineers_region_only():
    spec = _spec(regions=[{"box": [0.5, 0.5, 0.5, 0.8, 0.8, 0.8], "m": 0.02}])
    _core, tree = _tree(spec, _ball(0.2))
    _m, _p, mid, edge, _d = CT.mesh_of(tree)
    held = HB.region_holds(spec["regions"][0], mid)
    assert held.any() and edge[held].max() == pytest.approx(0.02)
    assert edge[(np.abs(mid + 0.65) < 0.1).all(axis=1)].min() > 0.02


def test_a_wall_distance_is_the_corners_far_away_within_the_share_asked():
    tris = _ball(0.2)
    rng = np.random.default_rng(1)
    P = np.concatenate([rng.uniform(-3, 3, (4000, 3)), tris[:, 0] * rng.uniform(0.95, 1.05, (len(tris), 1))])
    wd = HB.WallDistance(tris)
    true, near = wd(P), wd(P, far=0.01)
    assert (near >= true * (1 - 1e-12)).all() and (near / true).max() < 1.021
    close = true < wd.reach
    assert close.any() and np.array_equal(near[close], true[close])


def test_a_point_is_inside_by_the_times_a_look_crosses_the_wall():
    shells = np.concatenate([_ball(1.0), _ball(0.4)[:, ::-1]])           # a hollow: the inner ball is solid again
    P = np.array([[0.7, 0, 0], [0, 0, 0], [0, 0.1, 0.2], [0, -0.6, 0.3], [1.5, 0, 0], [0, 0, -1.2]])
    assert CT.inside(P, shells).tolist() == [True, False, False, True, False, False]


@pytest.mark.parametrize("ground", [False, True])
def test_the_core_round_a_body_is_one_sound_mesh_with_its_join(tmp_path, ground):
    spec = _spec()
    tris = _ball(0.2)
    if ground:
        spec["domain_min"] = [-1.28, -1.28, 0.0]
        spec["ground"] = {"name": "road", "axis": 2, "side": "min"}
    _stl(tmp_path / "bodyfit_surface.stl", tris * 1000)
    rec = HB.build_core(tmp_path, spec)
    assert rec["ok"], rec
    cubes = CT.load(tmp_path / HX.CORE_DIR / "core")
    assert _sound(cubes).sum() < 2.56 ** 3 and cubes["n_cells"] == rec["cubes"]
    assert [(p["name"], p["type"]) for p in cubes["patches"]] == [
        ("in", "patch"), ("out", "patch"), ("farfield", "patch"), *([("road", "wall")] if ground else []),
        (HX.JOIN_CORE, "patch")]
    with np.load(tmp_path / HX.JOIN_FILE) as z:
        pts, tri = z["points"], z["tris"]
        assert ("floor_mm" in z) == ground and float(z["cube_min_mm"]) == pytest.approx(rec["cube_min_m"] * 1000)
    assert len(tri) == rec["join_triangles"]
    # the join is closed: every edge between two triangles, but for its rim on the floor
    e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    once, count = np.unique(e, axis=0, return_counts=True)
    assert set(count) == ({1, 2} if ground else {2})
    assert np.abs(pts[once[count == 1]][..., 2]).max(initial=0.0) < 1e-9
    # and it faces the body, clear of it
    assert (np.linalg.norm(pts / 1000, axis=1) > 0.2).all()
    n = np.cross(pts[tri[:, 1]] - pts[tri[:, 0]], pts[tri[:, 2]] - pts[tri[:, 0]])
    assert (np.einsum("ij,ij->i", n, pts[tri].mean(axis=1)) < 0).mean() > 0.95


def test_the_cubes_inside_a_part_stand_in_its_fluid_only(tmp_path):
    # a hollow ball with a solid ball in it: the fluid is between the two
    _stl(tmp_path / "bodyfit_surface.stl", np.concatenate([_ball(0.5), _ball(0.1)[:, ::-1]]) * 1000)
    rec = HB.build_core(tmp_path, {"wall_m": 0.02, "max_m": 0.04, "far_m": 0.04, "layers": 0, "size_growth": 1.2,
                                   "interior_point": [0.3, 0, 0], "domain_min": [0, 0, 0], "domain_max": [1, 1, 1]},
                        internal=True)
    assert rec["ok"], rec
    cubes = CT.load(tmp_path / HX.CORE_DIR / "core")
    r = np.linalg.norm(cubes["points"], axis=1)
    assert 0.1 < r.min() < 0.3 and 0.3 < r.max() < 0.5
    assert [p["name"] for p in cubes["patches"] if p["nFaces"]] == [HX.JOIN_CORE]


def _band_of(core: dict) -> dict:
    """A band made up for the join of `core`: one tetrahedron on each of its triangles."""
    P, tri, _ids = CT.surface_of(core, HX.JOIN_CORE)
    t = tri[:, ::-1]                                                        # (out of the band is into the cubes)
    n = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    k, apex = len(t), len(P) + np.arange(len(t))
    top = P[t].mean(axis=1) + 0.2 * n / np.sqrt(np.linalg.norm(n, axis=1))[:, None]
    sides = np.concatenate([np.stack([t[:, i], apex, t[:, (i + 1) % 3]], axis=1) for i in range(3)])
    return {"points": np.concatenate([P, top]), "verts": np.concatenate([sides, t]).ravel(), "size": np.full(4 * k, 3),
            "owner": np.concatenate([np.tile(np.arange(k), 3), np.arange(k)]), "neighbour": np.zeros(0, np.int64),
            "n_cells": k, "patches": [{"name": "body", "type": "wall", "startFace": 0, "nFaces": 3 * k},
                                      {"name": HX.JOIN_BAND, "type": "patch", "startFace": 3 * k, "nFaces": k}]}


def test_the_band_is_sewn_to_the_cubes_face_to_face(tmp_path):
    _stl(tmp_path / "bodyfit_surface.stl", _ball(0.2) * 1000)
    assert HB.build_core(tmp_path, _spec())["ok"]
    core = CT.load(tmp_path / HX.CORE_DIR / "core")
    band = _band_of(core)
    pm = tmp_path / "constant" / "polyMesh"
    foam_write.write(pm, band)
    assert HB.join_core(tmp_path)[0] == ""
    m = CM.read(tmp_path)
    vol = _sound(m)
    n = band["n_cells"]
    assert m["n_cells"] == n + core["n_cells"]
    assert vol[:n] == pytest.approx(_sound(band), rel=1e-6) and vol[n:] == pytest.approx(_sound(core), rel=1e-9)
    assert [(p["name"], p["type"]) for p in HB.read_boundary(pm)] == [
        ("body", "wall"), ("in", "patch"), ("out", "patch"), ("farfield", "patch")]
    assert len(m["neighbour"]) == len(core["neighbour"]) + n
    # a band whose join has moved off the cubes' is not sewn there, and both sides say how many faces are left
    band["points"][0] += 1e-3
    foam_write.write(pm, band)
    why, _mended = HB.join_core(tmp_path)
    left = {p["name"]: p["nFaces"] for p in HB.read_boundary(pm)}
    assert why == f"the join was not stitched ({left[HX.JOIN_CORE]} + {left[HX.JOIN_BAND]} faces left)"
    assert 0 < left[HX.JOIN_BAND] < 20
    _sound(CM.read(tmp_path))


def test_a_mesh_written_as_text_reads_back_the_same(tmp_path, monkeypatch):
    monkeypatch.setattr(foam_write, "ROWS", 97)
    _core, tree = _tree(_spec(wall_m=0.04), _ball(0.2))
    m, faces, *_rest = CT.mesh_of(tree)
    m["patches"] = [{"name": f"side{i}", "type": "patch", "startFace": p["startFace"], "nFaces": p["nFaces"]}
                    for i, p in enumerate(faces)]
    foam_write.write(tmp_path / "constant" / "polyMesh", m)
    got = CM.read(tmp_path)
    assert got["points"] == pytest.approx(m["points"], abs=1e-12) and got["n_cells"] == m["n_cells"]
    for k in ("verts", "size", "owner", "neighbour"):
        assert np.array_equal(got[k], m[k]), k
    assert [(p["name"], p["startFace"], p["nFaces"]) for p in HB.read_boundary(tmp_path / "constant" / "polyMesh")] == [
        (p["name"], p["startFace"], p["nFaces"]) for p in m["patches"]]
