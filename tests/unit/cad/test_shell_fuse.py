# Responsibility: Verify that a general fuse one pair of faces breaks is mended there (cad/shell_fuse): the pair is found,
# the fuzzy value moved just enough to clear it, a grown patch left out only when nothing clears it; and that a pair is
# called stuck only when every other one has ended.
# Boundaries: small plane faces; what OpenCASCADE cannot do is played by the test (SF.fuse).
from __future__ import annotations

import time

import pytest

pytest.importorskip("OCP.BOPAlgo")

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: E402
from OCP.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt  # noqa: E402

from meshpipeline.cad import midsurface as ms  # noqa: E402
from meshpipeline.cad import shell_fuse as SF  # noqa: E402


def plane(at, normal, half=5.0):
    return BRepBuilderAPI_MakeFace(gp_Pln(gp_Ax3(gp_Pnt(*at), gp_Dir(*normal))), -half, half, -half, half).Face()


def three():
    return [plane((0, 0, 0), (0, 0, 1)), plane((0, 0, 0), (1, 0, 0)), plane((0, 0, 0), (0, 1, 0))]


class Broken:
    def HasErrors(self):  # noqa: N802 - OpenCASCADE's name
        return True


def breaks_at(monkeypatch, a, b, share):
    """The fuse fails whenever a and b are both in it and the fuzzy value is over `share` of 1e-3."""
    real = SF.fuse

    def fuse(args, fuzzy):
        faces = [f for x in args for f in ms._faces(x)]
        if fuzzy > share * 1e-3 and all(any(f.IsSame(x) for f in faces) for x in (a, b)):
            return Broken()
        return real(args, fuzzy)

    monkeypatch.setattr(SF, "fuse", fuse)


def test_a_sound_fuse_is_made_as_asked():
    b, args, out, did = SF.mended_fuse(three(), 1e-3)
    assert not b.HasErrors() and len(args) == 3 and out == [] and did == ""
    assert len(ms._faces(b.Shape())) == 12          # (each plane cut in four by the other two)


def test_the_failing_pair_is_found_and_cleared_at_the_nearest_value(monkeypatch):
    F = three()
    breaks_at(monkeypatch, F[0], F[2], 0.8)
    assert SF.troubled_pairs([[f] for f in F], 1e-3) == ([((0, 0), (2, 0))], [])
    b, _args, out, did = SF.mended_fuse(F, 1e-3, may_go={0, 1, 2})
    assert not b.HasErrors() and out == [] and "0.8 of" in did
    assert len(ms._faces(b.Shape())) == 12


def test_a_patch_nothing_clears_is_left_out_and_its_own_face_goes_in(monkeypatch):
    F = three()
    breaks_at(monkeypatch, F[0], F[2], 0.0)
    own = plane((0, 0, 0), (0, 1, 0), half=2.0)
    b, args, out, _did = SF.mended_fuse(F, 1e-3, may_go={2}, instead={2: own})
    assert not b.HasErrors() and out == [2] and any(a.IsSame(own) for a in args)
    with pytest.raises(ValueError):
        SF.mended_fuse(F, 1e-3)                      # (nothing may be left out: said)


def test_the_fewest_patches_go():
    pairs = [((0, 0), (9, 0)), ((0, 0), (8, 0)), ((3, 0), (9, 1))]
    assert SF.fewest({0, 3, 8}, pairs) == {0, 3}
    assert SF.fewest({0}, pairs) is None


def test_only_a_pair_that_outlasts_the_rest_is_stuck(monkeypatch):
    F = three()
    real = SF.fuse

    def fuse(args, fuzzy):
        if any(f.IsSame(F[0]) for f in args) and any(f.IsSame(F[1]) for f in args):
            time.sleep(300.0)
        return real(args, fuzzy)

    monkeypatch.setattr(SF, "fuse", fuse)
    groups = [[f] for f in F]
    assert SF.troubled_pairs(groups, 1e-3, patience_s=1.0) == ([], [((0, 0), (1, 0))])
    monkeypatch.setattr(SF, "fuse", real)
    assert SF.troubled_pairs(groups, 1e-3, patience_s=1.0) == ([], [])


def test_a_value_at_which_another_pair_never_ends_is_passed_over(monkeypatch):
    # (0, 2) fails above 0.8 of the value, (0, 1) never ends at 0.7 of it: 0.6 is used, the whole never tried at 0.7
    F = three()
    real, tried = SF.fuse, []

    def fuse(args, fuzzy):
        has = [any(f.IsSame(x) for f in args) for x in F]
        if len(args) > 2:
            tried.append(round(fuzzy / 1e-3, 2))
        if len(args) == 2 and has[0] and has[1] and abs(fuzzy - 0.7e-3) < 1e-9:
            time.sleep(300.0)
        b = real(args, fuzzy)
        return _Failed() if has[0] and has[2] and fuzzy > 0.75e-3 else b

    class _Failed:
        def HasErrors(self):  # noqa: N802
            return True

    monkeypatch.setattr(SF, "fuse", fuse)
    monkeypatch.setattr(SF, "PATIENCE_S", 1.0)
    b, _args, out, did = SF.mended_fuse(F, 1e-3, may_go={0, 1, 2})
    assert not b.HasErrors() and out == [] and "0.6" in did and tried == [1.0, 0.6]


def test_a_wild_tolerance_is_read_again_from_the_edges():
    from OCP.ShapeFix import ShapeFix_ShapeTolerance

    f = plane((0, 0, 0), (0, 0, 1))
    assert ms.true_tolerances(f, 1.0) is f
    ShapeFix_ShapeTolerance().SetTolerance(f, 3.0)
    from OCP.BRep import BRep_Builder

    BRep_Builder().UpdateFace(f, 1e-7)
    assert ms._max_tol(f) == pytest.approx(3.0)
    assert ms._max_tol(ms.true_tolerances(f, 1.0)) < 1e-5


def test_a_fuse_is_the_same_on_one_thread_and_on_several_in_a_forked_process_too(monkeypatch):
    import multiprocessing as mp

    from meshpipeline.cad import fork_map as fm

    faces = [plane((0, 0, z), (0, 0, 1)) for z in range(-4, 5)] + [plane((x, 0, 0), (1, 0, 0)) for x in range(-4, 5)]

    def read() -> list:
        from OCP.BRep import BRep_Tool
        from OCP.TopAbs import TopAbs_VERTEX
        from OCP.TopoDS import TopoDS

        b = SF.fuse(faces, 1e-3)
        out = []
        for f in ms._faces(b.Shape()):
            m = ms._map(f, TopAbs_VERTEX)
            for k in range(1, m.Extent() + 1):
                p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(m.FindKey(k)))
                out.append((p.X(), p.Y(), p.Z()))
        return out
    monkeypatch.setattr(fm, "threads", lambda: 1)
    one = read()
    monkeypatch.setattr(fm, "threads", lambda: 4)
    assert len(one) == 4 * 180 and read() == one
    recv, send = mp.get_context("fork").Pipe(duplex=False)
    with ms._OneThread():
        p = mp.get_context("fork").Process(target=lambda: send.send(read()))
        p.start()
        assert recv.poll(60) and recv.recv() == one
        p.join()


def test_the_cores_are_shared_with_the_workers_beside_it(monkeypatch):
    from meshpipeline.cad import fork_map as fm

    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "8")
    assert fm.threads() == 8
    assert fm.fork_map(lambda _x: fm.threads(), [1, 2, 3, 4], n_workers=4, min_items=2) == [2, 2, 2, 2]
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "0")
    assert fm.threads() == 1
