"""INT-tmp33 .. INT-tmp35: more of the hex core's internal run-ending stops made LOCAL, on synthetic inputs only (the
heavy steps - the wrap program, gmsh, the mesher - faked or not reached). INT-tmp32 is in test_bodyfit_leak_close."""
from __future__ import annotations

import pytest


# ------------------------------------------------------------- INT-tmp33: a wrap started late is not starved ----
def test_a_wrap_started_late_holds_no_clock_at_all():
    # INT-tmp33 as amended by INT-tmp48: the wrap is never cut to a staging deadline or a share of the job's time -
    # its programs run while they progress (watched), whenever the wrap started
    import inspect

    from meshpipeline.cad.alpha_wrap import inside as IW
    from meshpipeline.cad.alpha_wrap import inside_stage as S
    for gone in ("clocked", "CLOCK_FILE", "CLOCK_MIN_S", "LATE_WRAP_SHARE", "STAGE_SECONDS"):
        assert not hasattr(S, gone), gone
    assert "timeout_s" not in inspect.signature(S.stage_by_inside_wrap).parameters
    assert "timeout_s" not in inspect.signature(IW.wrap_inside).parameters
    assert "timeout" not in inspect.signature(IW.run_inside_program).parameters


def test_a_stalled_wrap_program_comes_back_stalled_with_the_watchs_words(tmp_path, monkeypatch):
    # #38: the wrap program stopped by its watch (never a clock) comes back {"ok": False, "stalled": True}: in
    # wrap_inside a FINER wrap that does so keeps the coarser one already built; a first wrap is refused in these words
    from meshpipeline.cad.alpha_wrap import inside as IW
    from meshpipeline.engines import progress_watch as PW
    t = [0.0]
    w = PW.Watch("wrap", clock=lambda: t[0], plain="wrapping of the part")
    t[0] = 2 * PW.STAGE_KINDS["wrap"].window_s
    assert w.stuck() is not None

    from meshpipeline.cad.alpha_wrap import watched as WA
    # the wall line's watched runner (WATCH-1) comes back stalled, in the watch's words

    class _Out:
        stopped, returncode = True, -15
        record = w.record(stopped="process group")
    monkeypatch.setattr(WA, "wrap_kind", lambda exe: ("wrap", None, None))
    monkeypatch.setattr(WA, "run_child", lambda *a, **k: _Out())
    r2 = IW.run_inside_program(tmp_path / "s.stl", tmp_path / "s.xyz", tmp_path / "o.stl", 1.0, 0.1, exe="wrapper")
    assert r2["ok"] is False and r2["stalled"] and r2["why"] and r2["watch"]["words"] == r2["why"]


# ------------------------------------------------------- INT-tmp34: one face, one opening on a fluid domain ----
def test_a_ring_and_the_disc_it_rims_go_one_to_each_opening():
    from meshpipeline.engines.bodyfit.fluid_solid import face_owners
    ring, disc = 0.0478, 0.00203                                     # m2: a 247 mm ring round a 51 mm disc
    areas = {"outlet_1": ring, "outlet_2": disc, "inlet": 0.073}
    both = ["outlet_1", "outlet_2"]
    assert face_owners([ring, disc], [both, both], areas) == ["outlet_1", "outlet_2"]
    assert face_owners([disc, ring], [both, both], areas) == ["outlet_2", "outlet_1"]
    # an opening that is the whole end (ring and disc) and one that is the disc: the disc to the disc's, the ring on
    assert face_owners([ring, disc], [both, both], {"outlet_1": ring + disc, "outlet_2": disc}) == both
    # a face one lid takes stays that opening's; no areas known: still one face each
    assert face_owners([0.073], [["inlet"]], areas) == ["inlet"]
    assert sorted(face_owners([ring, disc], [both, both], {})) == both


def test_an_opening_left_with_no_face_takes_back_the_face_that_matches_it():
    from meshpipeline.engines.bodyfit.fluid_solid import face_owners
    # both faces read nearer outlet_1's area: outlet_2 still gets the one of its claim nearest its own
    both = ["outlet_1", "outlet_2"]
    got = face_owners([0.03, 0.02], [both, both], {"outlet_1": 0.05, "outlet_2": 0.001})
    assert sorted(got) == ["outlet_1", "outlet_2"] and got[1] == "outlet_2"
    # one face two lids take: one opening keeps it, the other is left with none (the stop says so, as before)
    assert face_owners([0.03], [both], {"outlet_1": 0.03, "outlet_2": 0.03}) == ["outlet_1"]


def test_the_meshs_surface_step_tells_faces_with_one_centre_apart_by_area():
    import numpy as np

    from meshpipeline.engines.bodyfit.internal_mesh import MM, cap_of_face
    c = [0.0, 0.0, 0.3048]
    caps = [{"name": "outlet_1", "face_centroids": [c], "face_areas": [0.0478]},
            {"name": "outlet_2", "face_centroids": [[1e-18, 0.0, 0.3048]], "face_areas": [0.00203]}]
    at = MM * np.asarray(c)
    assert cap_of_face(at, lambda: 0.0478 * MM * MM, caps, 0.05) == "outlet_1"
    assert cap_of_face(at, lambda: 0.00203 * MM * MM, caps, 0.05) == "outlet_2"
    assert cap_of_face(at + 10.0, lambda: 0.0478 * MM * MM, caps, 0.05) is None          # the wall
    # a record written before the areas were kept: the nearest centre, as before
    old = [{"name": "a", "face_centroids": [c]}, {"name": "b", "face_centroids": [[0.001, 0.0, 0.3048]]}]
    assert cap_of_face(at, lambda: pytest.fail("area read with none recorded"), old, 2.0) == "a"


# ----------------------------------------- INT-tmp36: a triangle wall whose passages refuse tries the inside wrap ----
