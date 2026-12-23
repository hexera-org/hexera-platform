"""A part of triangles is given a new surface straight from them, face numbers kept (engineer/surface_remesh)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import surface_remesh as RE  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _box_with_a_ball_inside(tmp_path):
    """A box holding a sealed round cavity, as an STL."""
    box, ball = gmsh.model.occ.addBox(0, 0, 0, 40, 30, 20), gmsh.model.occ.addSphere(20, 15, 10, 6)
    gmsh.model.occ.cut([(3, box)], [(3, ball)])
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
    gmsh.model.mesh.generate(2)
    gmsh.write(str(tmp_path / "part.stl"))
    gmsh.clear()
    return tmp_path / "part.stl"


def _sheet():
    xyz = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    return xyz, np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3]])


@pytest.mark.parametrize("remesher", [True, False])
def test_the_faces_keep_their_numbers_and_the_volume_fills(model, tmp_path, monkeypatch, remesher):
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    if not remesher:
        monkeypatch.setattr(MMG, "mmgs_binary", lambda: "")
    elif not MMG.mmgs_binary():
        pytest.skip("no mmgs here")
    GF.load(gmsh, str(_box_with_a_ball_inside(tmp_path)))
    faces = {t for _d, t in gmsh.model.getEntities(2)}
    volumes = gmsh.model.getEntities(3)
    got = RE.replace(gmsh, 4.0)
    assert {t for _d, t in gmsh.model.getEntities(2)} == faces and gmsh.model.getEntities(3) == volumes
    assert ("meshed again" in got["words"]) is remesher
    gmsh.option.setNumber("Mesh.MeshSizeMax", 4)
    gmsh.model.mesh.generate(3)
    vol = gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(4)[0], "volume").sum()
    assert vol == pytest.approx(40 * 30 * 20 - 4 / 3 * np.pi * 6 ** 3, rel=0.01)


def test_an_open_surface_is_refused_with_the_reason():
    with pytest.raises(ValueError, match="do not close"):
        RE.remesh(*_sheet(), np.ones(3, int), 1.0)


def test_a_surface_that_crosses_itself_is_never_handed_on(monkeypatch):
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    monkeypatch.setattr(MMG, "mmgs_binary", lambda: "")
    one = np.array([[0, 0, 0], [4, 0, 0], [0, 4, 0], [0, 0, 4]], float)
    tet = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    xyz, tri = np.vstack([one, one + 0.7]), np.vstack([tet, tet + 4])
    with pytest.raises(ValueError, match="crosses itself"):
        RE.remesh(xyz, tri, np.ones(8, int), 1.0)


def test_the_triangles_as_read_give_each_body_its_own_volume_and_hollow():
    q = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]

    def box(lo, hi, inward=False):
        c = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1.0]])
        c = c * (hi - lo) + lo
        t = np.array([t for a in q for t in ((a[0], a[1], a[2]), (a[0], a[2], a[3]))])
        return c[t[:, ::-1] if inward else t]

    drawn = np.vstack([box(0.0, 10.0), box(2.0, 6.0, inward=True), box(20.0, 25.0)])
    near = drawn.reshape(-1, 3)
    tri = np.arange(len(near)).reshape(-1, 3)
    xyz, t, own, volumes = RE._bodies(drawn, near, [tri], [np.ones(len(tri), int)])
    assert sorted(len(f) for f in volumes.values()) == [1, 2]
    assert len(np.unique(own)) == 3 and RE.closed(t)
    assert abs(RE.volume(xyz, t)) == pytest.approx(1000 - 64 + 125)


@pytest.mark.parametrize("side", [1.0, 12.0])
def test_a_loose_piece_no_element_stands_on_is_left_out_and_said_or_refused(model, side):
    occ = gmsh.model.occ
    occ.addBox(0, 0, 0, 20, 20, 20)
    occ.addBox(40, 0, 0, side, side, side)
    occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
    gmsh.model.mesh.generate(3)
    assert RE.drop_loose(gmsh) == ""
    gmsh.model.mesh.clear([(3, 2)])                     # as the volume mesher left it: skinned, never filled
    n = len(gmsh.model.mesh.getElementsByType(2)[0])
    if side > 10:
        with pytest.raises(RuntimeError, match="were left empty"):
            RE.drop_loose(gmsh)
        return
    said = RE.drop_loose(gmsh)
    left = len(gmsh.model.mesh.getElementsByType(2)[0])
    assert "left out" in said and left < n and RE.drop_loose(gmsh) == ""


def _tube_beside_a_plate(gap):
    """A plate and a block standing `gap` over it, as triangles."""
    c = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float)
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6],
                  [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return np.vstack([c * (100, 80, 5), c * (30, 30, 20) + (20, 20, 5 + gap)]), np.vstack([f, f + 8])


def test_a_smaller_distance_is_asked_when_two_near_skins_pass_through_each_other(monkeypatch):
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    xyz, tri = _tube_beside_a_plate(0.05)
    asked: list = []

    def made(folder, x, t, face, size, off, fold, least):
        asked.append(dict(off))
        y = x.copy()
        if off[2] > 0.03:
            y[len(y) - 8:, 2] -= 0.06            # moved into the plate
        return y, t, face
    monkeypatch.setattr(MMG, "mmgs_binary", lambda: "here")
    monkeypatch.setattr(RE, "_mmgs", made)
    # (a deep crossing no local mend closes)
    monkeypatch.setattr(RE.FILL, "mend", lambda p, t, f, pairs=None: (t, f, {"spots": 0, "cut_share": 0, "left": 9}))
    got = RE.remesh(xyz, tri, np.repeat([1, 2], 12), 500.0)
    assert len(asked) > 1 and asked[-1][2] <= 0.03 < asked[0][2] and "meshed again" in got[3]


def test_a_surface_that_lost_a_spike_is_not_used_and_raw_slivers_only_when_allowed(monkeypatch):
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    xyz, tri = _tube_beside_a_plate(0.0)
    xyz, tri = xyz[:8], tri[:12]

    def shorter(folder, x, t, face, *a):
        y = x.copy()
        y[:, 0] = np.minimum(y[:, 0], 98.8)
        return y, t, face
    monkeypatch.setattr(MMG, "mmgs_binary", lambda: "here")
    monkeypatch.setattr(RE, "_mmgs", shorter)
    assert "as they are" in RE.remesh(xyz, tri, np.ones(12, int), 5.0)[3]
    with pytest.raises(ValueError, match="were lost.*not a mesh"):
        RE.remesh(xyz, tri, np.ones(12, int), 5.0, drawn=False)


def test_long_triangles_are_cut_to_the_size_on_the_same_surface():
    # a bar 100 x 1 x 1 of twelve triangles, two faces
    p = np.array([[x, y, z] for x in (0.0, 100.0) for y in (0.0, 1.0) for z in (0.0, 1.0)])
    t = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                  [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    f = np.where(np.arange(12) < 4, 1, 2)
    q, u, g = RE._cut_long(p, t, f, 7.0)
    e = np.linalg.norm(q[u] - q[np.roll(u, 1, axis=1)], axis=2)
    assert e.max() <= 7.0 and RE.closed(u) and len(RE.FILL.crossing_pairs(q, u)) == 0
    assert abs(RE.volume(q, u) - RE.volume(p, t)) < 1e-9
    ends = np.isclose(q[u][:, :, 0], 0).all(axis=1) | np.isclose(q[u][:, :, 0], 100).all(axis=1)
    assert (g[ends] == 1).all() and (g[~ends] == 2).all()
    same = RE._cut_long(p, t, f, 1e-4)                 # (too many: left as it came)
    assert same[1] is t


def test_a_mend_on_a_coarse_surface_cuts_out_little_and_says_how_far_off_it_is():
    """A flat box of a few large triangles, its bottom dented until the dent's point comes just through the top."""
    from meshpipeline.engineer import surface_refill as FILL

    xyz = np.array([[0, 0, 0], [100, 0, 0], [100, 60, 0], [0, 60, 0], [0, 0, 10], [100, 0, 10], [100, 60, 10], [0, 60, 10],
                    [45, 25, 10.5]], float)
    tri = np.array([[1, 0, 8], [2, 1, 8], [3, 2, 8], [0, 3, 8], [4, 5, 6], [4, 6, 7],
                    [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    face = np.zeros(len(tri), dtype=np.int64)
    pairs = FILL.crossing_pairs(xyz, tri)
    assert RE.closed(tri) and len(pairs)
    whole, _f, first = FILL.mend(xyz, tri, face, pairs)
    off = RE._off(xyz, tri, xyz, RE._new(whole, tri))
    p, t, f, did = RE._mend_drawn(xyz, tri, face, pairs, near=0.01, size=20.0)
    assert did["spots"] and not did["left"] and len(t) == len(f)
    assert RE.closed(t) and not len(FILL.crossing_pairs(p, t))
    assert did["off"] < off or first["left"]
    assert "mm off the triangles" in RE._mend_words(did)


def test_how_far_new_triangles_stand_off_the_old():
    xyz = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [10, 10, 0], [5, 5, 4.0]], float)
    old = np.array([[0, 1, 2], [1, 3, 2]])
    assert RE._off(xyz, old, xyz, RE._new(old, old)) == 0.0
    assert RE._off(xyz, old, xyz, RE._new(np.array([[0, 1, 2], [1, 4, 2]]), old)) == pytest.approx(2.0)


def test_a_remesher_that_only_stops_is_not_asked_for_ever(monkeypatch):
    """(22 Dec: every try stopped, "no worse than the last" read as getting on, and the distance went down to 1e-109 mm.)"""
    xyz, tri = np.array([[0, 0, 0], [9, 0, 0], [0, 9, 0], [0, 0, 9.0]]), np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    ran = []
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    def stops(folder, x, t, face, size, off, fold, least):
        ran.append(min(off.values()))
        raise RuntimeError("exit 2")
    monkeypatch.setattr(MMG, "mmgs_binary", lambda: "here")
    monkeypatch.setattr(RE, "_mmgs", stops)
    with pytest.raises(ValueError, match="exit 2"):
        RE.remesh(xyz, tri, np.ones(4, dtype=int), 5.0, drawn=False)
    assert 1 < len(ran) <= 4 and min(ran) > 1e-3


def test_a_part_with_more_faces_than_the_remesher_takes_distances_for_holds_none_looser_than_asked():
    rng = np.random.default_rng(1)
    for n in (3, RE.OWN_MAX + 1, RE.OWN_MAX + 2, 500):
        off = dict(enumerate(np.exp(rng.normal(0, 2, n)).tolist()))
        rest, own = RE._off_rows(off)
        assert len(own) <= RE.OWN_MAX
        assert all(own.get(k, rest) <= v * (1 + 1e-12) for k, v in off.items())
        loose = [v / own.get(k, rest) for k, v in off.items()]
        assert np.median(loose) < 3 and all(own[k] == off[k] for k in own)
    alike = {**dict.fromkeys(range(400), 0.5), 400: 0.01, 401: 9.0}
    assert RE._off_rows(alike) == (0.5, {400: 0.01, 401: 9.0})


def test_what_a_mend_cut_out_is_said_and_asked_no_closer(monkeypatch):
    """22 Dec: two triangles of 6,087 went with a crossing, no distance brought them back, and the part was wrapped."""
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    xyz, tri = _tube_beside_a_plate(0.05)
    tried: list = []

    def crossing(folder, x, t, face, size, off, *a):
        tried.append(off)
        y = x.copy()
        y[len(y) - 8:, 2] -= 0.06                       # moved into the plate
        return y, t, face

    def mended(p, t, f, pairs=None):
        q = p.copy()
        q[len(q) - 8:, 2] += 0.06
        p[:] = q
        return t.copy(), f, {"spots": 1, "cut_share": 0.001, "left": 0}
    monkeypatch.setattr(MMG, "mmgs_binary", lambda: "here")
    monkeypatch.setattr(RE, "_mmgs", crossing)
    monkeypatch.setattr(RE.FILL, "mend", mended)
    monkeypatch.setattr(RE.FILL, "AREA_SHARE", 1.0)     # (few triangles, so the ones that cross are most of it)
    before = []

    def lost(x, u, detail, p, t):
        before.append(len(before))
        return np.array([3]) if len(before) == 1 else np.zeros(0, int)       # (gone after the mend, there before it)
    monkeypatch.setattr(RE.DETAIL, "lost", lost)
    how = RE.remesh(xyz, tri, np.repeat([1, 2], 12), 500.0)[3]
    assert len(tried) == 1 and RE.NOT_IN_IT + "1 small place(s) of F1 cut out" in how and "every other feature" in how
