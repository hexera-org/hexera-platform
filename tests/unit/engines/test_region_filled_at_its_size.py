# Responsibility: A SIZE ASKED IN A FLUID IS THE SIZE ITS CELLS HAVE, tetrahedra too (the live manifold, 22 Dec: a 16 mm branch asked at 1.3 mm was filled by tetrahedra of 1.7, its 2.5 mm header by 3.6: gmsh's come out coarser than the field they are filled by), outside a body and inside a part; what nobody sized grows back to what it was.
# Boundaries: the two fills' own size fields on small rooms meshed here; the whole route is the lab's.
# Collaborates with: meshpipeline.engines.region_size, engines/bodyfit/bodyfit_mesh.py (fill_sizes), engines/bodyfit/internal_mesh.py (_volume_options), engines/cell_size.py.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import cell_size as CS
from meshpipeline.engines import region_size as RG

gmsh = pytest.importorskip("gmsh")

ROOM, WALL, ASKED = 60.0, 4.0, 2.0
#: metres: well inside the room, so no cell of its wall is in it
PLACES = {"box": {"box": [0.018, 0.018, 0.018, 0.042, 0.042, 0.042]}, "sphere": {"sphere": [0.03, 0.03, 0.03, 0.013]},
          "cylinder": {"cylinder": [0.016, 0.03, 0.03, 0.044, 0.03, 0.03, 0.011]}, "cone": {"cone": [0.016, 0.03, 0.03, 0.044, 0.03, 0.03, 0.009, 0.013]}}


def _room(algorithm: int, sizes):
    """A room meshed at WALL on its walls and filled as `sizes(gmsh, its walls)` says: each tetrahedron's (centre, size, volume)."""
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, ROOM, ROOM, ROOM)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", WALL)
        gmsh.option.setNumber("Mesh.MeshSizeMin", WALL)
        gmsh.model.mesh.generate(2)
        sizes(gmsh, [t for _d, t in gmsh.model.getEntities(2)])
        gmsh.option.setNumber("Mesh.Algorithm3D", algorithm)
        gmsh.model.mesh.generate(3)
        tags, xyz, _p = gmsh.model.mesh.getNodes()
        at = np.zeros(int(tags.max()) + 1, np.int64)
        at[tags.astype(np.int64)] = np.arange(len(tags))
        X, T = xyz.reshape(-1, 3), at[np.asarray(gmsh.model.mesh.getElementsByType(4)[1], np.int64)].reshape(-1, 4)
    finally:
        gmsh.finalize()
    a, b, c, d = (X[T[:, k]] for k in range(4))
    return X[T].mean(axis=1), CS.of_solids(X, T), np.abs(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a)) / 6.0


def _middle(got, ref, inside: bool = True) -> float:
    C, H, V = got
    d = RG.outside({k: np.asarray(v) * 1e3 for k, v in ref.items()}, C)
    on = d <= 0.0 if inside else d > 14.0
    return CS.middle(H[on], V[on])


@pytest.mark.parametrize("algorithm", (10, 1))
@pytest.mark.parametrize("place", ("box", "cylinder", "cone"))
def test_a_region_outside_a_body_is_filled_at_the_size_asked(algorithm, place):
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    spec = {"wall_m": WALL * 1e-3, "min_m": WALL * 1e-3, "far_m": 1.5 * WALL * 1e-3, "growth_rate": 0.4}

    def fill(regions):
        return _room(algorithm, lambda g, walls: BM.fill_sizes(g, {**spec, "regions": regions}, walls, {}, graded=False, algorithm=algorithm))
    asked, plain = fill([{**PLACES[place], "m": ASKED * 1e-3}]), fill([])
    assert _middle(asked, PLACES[place]) == pytest.approx(ASKED, rel=0.1)
    assert _middle(plain, PLACES[place]) > 1.8 * ASKED
    assert _middle(asked, PLACES[place], inside=False) == pytest.approx(_middle(plain, PLACES[place], inside=False), rel=0.12)


@pytest.mark.parametrize("place", PLACES)
def test_a_region_inside_a_part_is_filled_at_the_size_asked(tmp_path, place):
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    from meshpipeline.engines.bodyfit import internal_plan as IP
    grid = np.stack(np.meshgrid(*[np.linspace(0, ROOM, 16)] * 3, indexing="ij"), -1).reshape(-1, 3)
    wall = grid[((grid == 0) | (grid == ROOM)).any(axis=1)] * 1e-3
    IP.write_sizes(tmp_path / IP.SIZE_FILE, wall, np.full(len(wall), WALL * 1e-3))
    spec = {"size_file": IP.SIZE_FILE, "min_m": ASKED * 1e-3, "max_m": 1.5 * WALL * 1e-3, "size_growth": 1.05}

    def fill(regions, rec):
        return _room(10, lambda g, _w: IM._volume_options(g, {**spec, "regions": regions}, tmp_path, rec))
    rec: dict = {}
    got = fill([{**PLACES[place], "m": ASKED * 1e-3}], rec)
    assert rec["sizes_from"].get("field"), "gmsh reads the law itself, not point by point through Python"
    assert _middle(got, PLACES[place]) == pytest.approx(ASKED, rel=0.1)
    assert _middle(fill([], {}), PLACES[place]) > 1.8 * ASKED


def test_the_law_inside_a_part_can_be_asked_of_no_point():
    """22 Dec, manifold: the pass that gives a passage its 12 cells had no places to add, asked the law of none, and was undone."""
    from meshpipeline.engines.bodyfit import internal_plan as IP
    law = IP.SizeLaw(np.eye(3), np.ones(3), 4.0, places=[(1.0, lambda X: np.zeros(len(X)))])
    assert law.many(np.zeros((0, 3))).shape == (0,) == law.many(np.zeros((0, 3)), 2.0).shape


def test_the_law_asked_one_point_at_a_time_is_the_one_asked_of_many():
    from meshpipeline.engines.bodyfit.size_field import Law
    base = Law(lambda *_a: 4.0, lambda X, within=0.0: np.full(len(X), 4.0))
    asked = [{**PLACES["sphere"], "m": 0.002}, {**PLACES["box"], "m": 0.003}]
    law = RG.filled(base, asked, 10, 1e3)
    X = np.random.default_rng(4).uniform(0, ROOM, (400, 3))
    assert law.many(X) == pytest.approx([law(3, 1, *p, 1e22) for p in X])
    assert set(np.round(law.many(X), 4)) == {4.0, round(2 / 1.455, 4), round(3 / 1.455, 4)}
    assert (law.many(X, 5.0) <= law.many(X)).all() and RG.filled(base, [], 10, 1e3) is base
