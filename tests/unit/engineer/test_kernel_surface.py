# Responsibility: a CAD face gmsh cannot mesh does not stop the part: its surface is made from the CAD kernel's own
#   triangles, meshed again; every face and part keeps its number, parts that share a face still share it, and the way is
#   taken last and said.
from __future__ import annotations

import json

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.cad.alpha_wrap import remesh as MMG  # noqa: E402
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
from meshpipeline.engineer import kernel_surface as KERNEL  # noqa: E402
from meshpipeline.engineer.routes import gmsh_fea as R  # noqa: E402
from meshpipeline.engineer.routes.base import BuildResult  # noqa: E402


@pytest.mark.skipif(not MMG.mmgs_binary(), reason="the surface remesher is not on this machine")
def test_parts_from_the_kernels_triangles_keep_their_numbers_and_their_shared_face():
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        a = gmsh.model.occ.addBox(0, 0, 0, 20, 10, 10)
        b = gmsh.model.occ.addBox(20, 0, 0, 8, 10, 10)
        gmsh.model.occ.fragment([(3, a)], [(3, b)])
        gmsh.model.occ.addCylinder(0, 30, 0, 25, 0, 0, 3)
        gmsh.model.occ.synchronize()
        want = {v: (gmsh.model.occ.getMass(3, v), {abs(s) for _d, s in gmsh.model.getBoundary([(3, v)], oriented=False)})
                for _d, v in gmsh.model.getEntities(3)}
        shared = set.intersection(*(want[v][1] for v in (a, b)))
        assert len(shared) == 1
        got = KERNEL.replace(gmsh, 3.0)
        assert "CAD kernel's own triangles" in got["words"]
        PREP.mark_each(gmsh)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        PREP.generate_volumes(gmsh)
        assert {v for _d, v in gmsh.model.getEntities(3)} == set(want)
        for v, (mass, faces) in want.items():
            assert {abs(s) for _d, s in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)} == faces
            _t, _e, nodes = gmsh.model.mesh.getElements(3, v)
            xyz = np.array([gmsh.model.mesh.getNode(int(n))[0] for n in nodes[0]]).reshape(-1, 4, 3)
            vol = np.abs(np.einsum("ij,ij->i", xyz[:, 1] - xyz[:, 0],
                                   np.cross(xyz[:, 2] - xyz[:, 0], xyz[:, 3] - xyz[:, 0]))).sum() / 6
            assert vol == pytest.approx(mass, rel=0.02)
        (one,) = shared
        used = [{int(n) for n in gmsh.model.mesh.getElements(3, v)[2][0]} for v in (a, b)]
        on = {int(n) for n in gmsh.model.mesh.getElements(2, one)[2][0]}
        assert on and on <= used[0] and on <= used[1]
    finally:
        gmsh.finalize()


def test_the_kernels_triangles_are_the_last_way_and_the_first_error_stands(tmp_path, monkeypatch):
    calls = []

    def route(works):
        def once(self, run_dir, build_id, controls, *, stall_s, **how):
            calls.append(how)
            out = run_dir / "builds" / build_id
            out.mkdir(parents=True, exist_ok=True)
            (out / "job.json").write_text(json.dumps({"cad": self.cad}))
            ok = works and bool(how.get("kernel"))
            return BuildResult(build_id=build_id, ok=ok, seconds=1.0, engine="gmsh", notes=[],
                               error="" if ok else "Impossible to mesh periodic surface 37")
        monkeypatch.setattr(R.GmshFea, "_build_once", once)
        return R.GmshFea(tmp_path / "part.step")

    assert route(True).build(tmp_path, "b1", []).ok and calls[-1] == {"kernel": True, "each_part": True}
    r = route(False).build(tmp_path, "b2", [])
    assert not r.ok and r.error.startswith("Impossible to mesh periodic surface 37; from the CAD kernel's own triangles")


@pytest.mark.skipif(not MMG.mmgs_binary(), reason="the surface remesher is not on this machine")
def test_a_face_the_kernel_cannot_triangulate_is_filled_and_keeps_its_number(monkeypatch):
    from meshpipeline.engineer import gmsh_facts as GF

    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        v = gmsh.model.occ.addBox(0, 0, 0, 20, 10, 10)
        gmsh.model.occ.synchronize()
        real = GF.kernel_triangles
        monkeypatch.setattr(GF, "kernel_triangles", lambda g, d, off=None: ({s: x for s, x in real(g, d, off)[0].items() if s != 3}, 0.0))
        KERNEL.replace(gmsh, 4.0)
        assert {abs(s) for _d, s in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)} == set(range(1, 7))
        assert len(gmsh.model.mesh.getElements(2, 3)[1][0]) > 0
    finally:
        gmsh.finalize()


def test_a_part_that_closes_no_other_way_is_wrapped_and_said(monkeypatch):
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        v = gmsh.model.occ.addBox(0, 0, 0, 20, 10, 10)
        gmsh.model.occ.synchronize()

        def refuse(*a, **k):
            raise ValueError("it crosses itself at 7 place(s)")
        monkeypatch.setattr(KERNEL.REMESH, "remesh", refuse)
        got = KERNEL.replace(gmsh, 4.0)
        assert f"part {v}: it crosses itself at 7 place(s)" in got["words"] and "wrapped in a closed skin" in got["words"]
        assert {s for _d, s in gmsh.model.getEntities(2)} == set(range(1, 7))
    finally:
        gmsh.finalize()


def test_specks_of_one_face_inside_another_take_its_number():
    from meshpipeline.engineer import surface_remesh as RE

    n = 12
    x, y = np.meshgrid(np.arange(n + 1.0), np.arange(n + 1.0), indexing="ij")
    p = np.column_stack([x.ravel(), y.ravel(), 0 * x.ravel()])
    k = np.arange((n + 1) ** 2).reshape(n + 1, n + 1)
    a, b, c, d = (q.ravel() for q in (k[:-1, :-1], k[1:, :-1], k[1:, 1:], k[:-1, 1:]))
    t = np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, d])])
    clean = np.where(p[t].mean(axis=1)[:, 0] < 6, 1, 2)
    f = clean.copy()
    f[np.flatnonzero(clean == 1)[[5, 40]]] = 2
    f[np.flatnonzero(clean == 2)[17]] = 1
    assert (RE._calm(p, t, f) == clean).all() and (RE._calm(p, t, clean) == clean).all()


@pytest.mark.skipif(not MMG.mmgs_binary(), reason="the surface remesher is not on this machine")
def test_a_part_touching_itself_along_a_line_is_meshed():
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        # two bars meeting along one edge, joined by a bridge beside it: one solid, one edge between four faces
        occ = gmsh.model.occ
        a, b = occ.addBox(0, 0, 0, 10, 10, 20), occ.addBox(10, 10, 0, 10, 10, 20)
        c = occ.addBox(0, 10, -5, 20, 10, 5)
        d = occ.addBox(0, 0, -5, 20, 10, 5)
        got, _m = occ.fuse([(3, a)], [(3, b), (3, c), (3, d)])
        occ.synchronize()
        assert len(got) == 1
        mass = occ.getMass(3, got[0][1])
        KERNEL.replace(gmsh, 5.0)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.model.mesh.generate(3)
        nodes = gmsh.model.mesh.getElements(3)[2][0]
        x = np.array([gmsh.model.mesh.getNode(int(n))[0] for n in nodes]).reshape(-1, 4, 3)
        vol = np.abs(np.einsum("ij,ij->i", x[:, 1] - x[:, 0], np.cross(x[:, 2] - x[:, 0], x[:, 3] - x[:, 0]))).sum() / 6
        assert vol == pytest.approx(mass, rel=1e-3)
    finally:
        gmsh.finalize()


def test_corners_apart_by_rounding_alone_are_one():
    a = np.array([[[0.0, 0, 0], [100, 0, 0], [0, 100, 0]], [[100 + 1e-12, 0, 0], [0, 100, 0], [100, 100, 0]],
                  [[0, 0, 0.001], [100, 0, 5], [0, 100, 5]]])
    got = KERNEL._one_corner(a)
    assert len(np.unique(got.reshape(-1, 3), axis=0)) == 7 and np.abs(got - a).max() < 1e-11


def test_a_face_the_kernel_leaves_out_is_asked_for_again_coarser(monkeypatch):
    from meshpipeline.engineer import gmsh_facts as GF

    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 30, 5)
        gmsh.model.occ.synchronize()
        real, asked = GF._kernel_faces, []

        def one_missing(path, diag, fine):
            asked.append(fine)
            return real(path, diag, fine)[0 if fine == GF.KERNEL_FINE[1] else 1:]
        monkeypatch.setattr(GF, "_kernel_faces", one_missing)
        faces, off = GF.kernel_triangles(gmsh, 100.0)
        assert len(faces) == 3 and asked == list(GF.KERNEL_FINE[:2]) and off == pytest.approx(0.2)
        asked.clear()
        monkeypatch.setattr(GF, "_kernel_faces", real)
        assert GF.kernel_triangles(gmsh, 100.0)[1] == pytest.approx(0.1)       # (all there: the finest is kept)
    finally:
        gmsh.finalize()
