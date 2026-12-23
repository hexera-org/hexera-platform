"""The last way for triangles that cross each other: wrapped from outside, measured, said (engineer/surface_remesh)."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engineer import surface_remesh as RE


def _box(lo, size):
    c = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * size + lo
    f = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6],
                  [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    return c, f


def test_two_pieces_that_cross_are_wrapped_into_one_and_keep_their_faces():
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    if not MMG.mmgs_binary():
        pytest.skip("no mmgs here")
    (a, fa), (b, fb) = _box((0, 0, 0), (40, 30, 20)), _box((30, 10, 5), (40, 10, 10))
    xyz, tri = np.vstack([a, b]), np.vstack([fa, fb + 8])
    face = np.repeat([3, 7], 12)
    assert RE.crossings(xyz, tri)
    p, t, f, how = RE.wrapped(xyz, tri, face, 4.0)
    assert RE.closed(t) and RE.crossings(p, t) == 0 and set(np.unique(f)) == {3, 7}
    # the union, not the sum of the two; the skin lies a hair outside
    assert abs(RE.volume(p, t)) == pytest.approx(40 * 30 * 20 + 30 * 10 * 10, rel=0.05)
    assert p[t[f == 7]][:, :, 0].max() > 69
    assert "wrapped in a closed skin" in how and "mm outside" in how


def test_a_wrap_that_lets_the_outside_in_is_refused(monkeypatch):
    import meshpipeline.cad.surface_wrap as W

    xyz, tri = _box((0, 0, 0), (40, 30, 20))
    small, _ = _box((0, 0, 0), (10, 10, 10))
    monkeypatch.setattr(W, "wrap_surface", lambda *a, **k: W.WrapResult(verts=small / 1000, faces=tri, labels=np.array(
        ["1"] * 12, dtype=object), report={}))
    with pytest.raises(ValueError, match="holds 4% of the volume"):
        RE.wrapped(xyz, tri, np.ones(12, int), 4.0)


def test_a_wrap_of_several_pieces_fills_a_volume_each(tmp_path, monkeypatch):
    gmsh = pytest.importorskip("gmsh")
    import meshpipeline.cad.surface_wrap as W
    from meshpipeline.engineer import gmsh_facts as GF

    (a, fa), (b, fb), (c, fc) = _box((0, 0, 0), (40, 30, 20)), _box((60, 0, 0), (20, 20, 20)), _box((5, 5, 5), (9, 9, 9))
    xyz, tri = np.vstack([a, b, c]), np.vstack([fa, fb + 8, fc + 16])
    GF._write_stl(tmp_path / "p.stl", xyz[tri[:24]])
    monkeypatch.setattr(W, "wrap_surface", lambda T, labels, **k: W.WrapResult(
        verts=xyz / 1000, faces=tri, labels=np.array([labels[0]] * len(tri), dtype=object), report={}))
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        GF.load(gmsh, str(tmp_path / "p.stl"))
        RE.replace(gmsh, 5.0, wrap=True)
        assert len(gmsh.model.getEntities(3)) == 2         # (the piece inside the first is inside the part)
        gmsh.model.mesh.generate(3)
        each = [gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(4, v)[0], "volume").sum()
                for _d, v in gmsh.model.getEntities(3)]
        assert sorted(each) == pytest.approx([8000, 24000], rel=0.02)
    finally:
        gmsh.finalize()
