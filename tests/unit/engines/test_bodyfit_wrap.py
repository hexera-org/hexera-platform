# Responsibility: Verify what a wrapped wall's delivery says (LAD-cfd-30/31, CFDREQ-56, WRAP-6): the first cells said against
# the ask, the wrap's sentence in the delivered record and message, a refusal in plain words. The run on such a wall:
# test_hexcore_one_way.py.
# Boundaries: pure parts; no mesher, no native program.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import prism_layers as PL
from meshpipeline.engines.bodyfit import wrapped_run as WRP


def _box(n: int = 6, size: float = 10.0) -> tuple[np.ndarray, np.ndarray]:
    from meshpipeline.cad.alpha_wrap.mesh_ops import weld
    T = []
    g = np.linspace(0.0, size, n + 1)
    for ax in range(3):
        u, v = [a for a in range(3) if a != ax]
        for side in (0.0, size):
            for i in range(n):
                for j in range(n):
                    q = []
                    for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = np.zeros(3)
                        p[ax], p[u], p[v] = side, g[i + di], g[j + dj]
                        q.append(p)
                    T += [(q[0], q[1], q[2]), (q[0], q[2], q[3])]
    V, F = weld(np.array(T), tol=1e-9)
    nrm = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    inward = np.einsum("ij,ij->i", nrm, V[F].mean(axis=1) - size / 2) < 0
    F[inward] = F[inward][:, [0, 2, 1]]
    return V, F


def test_the_wrap_says_why_the_solids_or_faces_were_not_meshed_as_drawn():
    from meshpipeline.cad.alpha_wrap.words import why_wrapped
    assert "could not be joined into one body" in why_wrapped("join")
    assert "faces could not be meshed as drawn" in why_wrapped("faces")


def _extent(lo, hi, largest, volume, solids=1):
    return {"lo": list(lo), "hi": list(hi), "largest": largest, "volume": volume, "solids": solids, "faces": 10}


def test_a_join_that_lost_the_part_is_not_kept():
    """LAD-cfd-tmp6: the join keeps the part when its body spans the solids' box and holds the largest solid."""
    ref = _extent((-63, -44, -852), (63, 86.5, 3.7), 178622.0, 1.14139e6, solids=30)
    kept = _extent((-63, -44, -852), (63, 86.5, 3.7), 1.14112e6, 1.14112e6)
    assert BM.join_lost(ref, kept) == ""
    screw = _extent((-52.3, 1.8, -134.5), (-46.3, 4.8, -128.5), 63.0, 63.0)    # the plain join of the lab hull
    assert "no longer spans the part" in BM.join_lost(ref, screw)
    hollow = _extent((-63, -44, -852), (63, 86.5, 3.7), 2086.0, 2086.0)       # the box kept, the volume gone
    assert "less than the part's largest solid" in BM.join_lost(ref, hollow)
    # overlapping solids join into less than their sum, and that is no loss
    assert BM.join_lost(ref, _extent(ref["lo"], ref["hi"], 9e5, 9e5)) == ""


def test_the_join_is_kept_when_it_keeps_the_part():
    """LAD-cfd-tmp6 on real solids: two touching boxes and one inside join and keep the part."""
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("t")
        occ = gmsh.model.occ
        occ.addBox(0, 0, 0, 10, 10, 10)
        occ.addBox(10, 0, 0, 10, 10, 10)
        occ.addBox(5, 5, 5, 2, 2, 2)                    # inside the first: absorbed by the join
        occ.synchronize()
        rec: dict = {}
        assert BM.join_solids(gmsh, rec)
        j = rec["join"]
        assert j["rule"] == BM.RULE_JOIN and j["kept"] and j["solids"] == 3
        assert j["joined"]["solids"] == 1 and abs(j["joined"]["volume_mm3"] - 2000.0) < 1e-6
    finally:
        gmsh.finalize()


def test_pieces_touching_along_a_line_are_found_on_the_cad_before_any_wall_is_meshed():
    """LAD-cfd-tmp6: two cubes meeting only along one edge stay two solids after the join, and that edge borders four
    faces: the wall stage wraps the file without meshing it (no wall on it can be filled)."""
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("t")
        occ = gmsh.model.occ
        occ.addBox(0, 0, 0, 1, 1, 1)
        occ.addBox(1, 1, 0, 1, 1, 1)
        occ.fuse([(3, 1)], [(3, 2)])
        occ.removeAllDuplicates()
        occ.synchronize()
        assert len(BM.brep_shared_curves(gmsh)) == 1
        gmsh.clear()
        occ.addBox(0, 0, 0, 1, 1, 1)
        occ.addCylinder(3, 0, 0, 0, 0, 1, 0.5)                                  # a seam: one face on both sides
        occ.synchronize()
        assert BM.brep_shared_curves(gmsh) == []
    finally:
        gmsh.finalize()


def test_the_plan_scale_caps_the_stack_and_the_first_cells_say_it():
    V, F = _box(n=10, size=10.0)
    V = V - 5.0
    Fo = F[:, [0, 2, 1]]                       # the wall faces into the fluid: outward of the box is the air
    full = PL.build(V, Fo, first=0.02, growth=1.2, n=3, rec={})
    half = PL.build(V, Fo, first=0.02, growth=1.2, n=3, rec={}, plan_scale=np.full(len(V), 0.5))
    assert half.s.max() <= 0.5 + 1e-12 and full.s.max() > 0.5
    fc = PL.first_cells(half, 0.02)
    assert fc["rule"] == "CFDREQ-56" and fc["asked_mm"] == 0.02
    assert fc["area_at_ask_share"] == 0.0 and fc["area_half_ask_share"] > 0.0
    # CFDREQ-904: a column lowered to half (under three first layers) has them even, each over half the asked one
    assert 0.01 - 1e-12 <= fc["first_p50_mm"] < 0.02


def test_the_first_cell_sentence_says_asked_against_reached():
    s = WRP.first_cell_words({"asked_mm": 0.3, "area_at_ask_share": 0.19, "area_half_ask_share": 0.72,
                              "first_p50_mm": 0.2})
    assert "0.3 mm" in s and "19%" in s and "72%" in s and "0.2 mm" in s
    assert "as asked" in WRP.first_cell_words({"asked_mm": 0.3, "area_at_ask_share": 1.0, "area_half_ask_share": 1.0})
    assert WRP.first_cell_words(None) == ""


def _wrap_record() -> dict:
    return {"wrap": {"reason": "not_closed", "alpha_mm": 1.3, "sealed_gap_mm": 2.6, "wall_triangles": 146080,
                     "first_cells": {"asked_mm": 0.313, "area_at_ask_share": 0.19, "area_half_ask_share": 0.72,
                                     "first_p50_mm": 0.2},
                     "distances": {"wall_to_file_p95_mm": 0.0634, "wall_to_file_max_mm": 0.493,
                                   "file_to_wall_p95_mm": 0.0626, "file_to_wall_max_mm": 3.99,
                                   "sharp_edges_p95_mm": 0.8, "sharp_edges_max_mm": 3.1}}}


def test_a_delivered_wrapped_mesh_carries_its_own_numbers():
    d = WRP.delivered(_wrap_record())
    assert d["wrapped"] and d["rule"] == "LAD-cfd-30"
    for part in ("wrapped surface", "0.063 mm", "0.49 mm", "2.6 mm", "0.8 mm", "CAD repaired"):
        assert part in d["words"], part
    assert "0.31 mm" in d["first_cell_words"]


def test_the_job_record_and_the_message_say_the_wrap(tmp_path):
    from meshpipeline.application import final_result as FR
    from meshpipeline.application.final_result import RunOutcome
    q = {"cells": 1_106_300, "wrap": WRP.delivered(_wrap_record())}
    outcome = RunOutcome(executor_success=True, quality=q)
    rec = FR.mesh_size_record(outcome, str(tmp_path))
    assert rec["wrap"]["sealed_gap_mm"] == 2.6 and "wrapped surface" in rec["wrap"]["words"]
    fr = FR.FinalResult(schema_version=FR.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                        status=FR.TerminalStatus.succeeded, engine="bodyfit", purpose="external_cfd",
                        executor_success=True)
    fr = FR.with_mesh_size(fr, rec)
    line = FR._mesh_size_line(fr)
    assert line.startswith("Size: ") and "wrapped surface" in line and "first wall cell" in line
    assert "wrapped surface" in FR.render_message(fr)


def test_a_refusal_is_said_in_plain_words():
    r = WRP.refused_output({"wrap": {"refused": "this file is open surfaces, not a closed body"}})
    assert "open surfaces" in r and "CAD repaired" in r


def test_fewer_layers_than_asked_are_said():
    s = WRP.first_cell_words({"asked_mm": 0.065, "area_at_ask_share": 0.8, "area_half_ask_share": 0.95},
                             {"asked": 15, "used": 9})
    assert "15 wall layers were asked" in s and "hold 9" in s


def test_a_wall_over_the_target_is_remeshed_coarser_and_says_so(tmp_path, monkeypatch):
    from meshpipeline.cad.alpha_wrap import remesh as RM
    from meshpipeline.cad.alpha_wrap import words as WD
    V, F = _box(n=8)
    calls: list = []

    def fake_mmgs(exe, workdir, V_, F_, ref, sv, bounds, *, hmin, hmax, timeout):
        calls.append((float(np.median(sv)), float(bounds[0]), hmax))
        return (V, F) if len(calls) > 1 else _box(n=20)   # the first pass overshoots the target
    monkeypatch.setattr(RM, "_mmgs", fake_mmgs)
    monkeypatch.setattr(RM, "smooth_crossings", lambda W, G: (W, {"rounds": [0]}))
    W, G, rec = RM.remesh(V, F, tmp_path, hmax=2.0, hmin=0.01, thin_floor=0.01, timeout=60, exe="mmgs", target=1000)
    lim = rec["budget_limited"]
    assert len(calls) == 2 and lim["first_triangles"] == 4800 and lim["triangles"] == len(F)
    assert calls[1][0] > calls[0][0] and calls[1][1] > calls[0][1] and calls[1][2] > calls[0][2]
    assert lim["scale"] == pytest.approx((4800 / 1000) ** 0.5, rel=1e-3)
    s = WD.delivered_words({"reason": "stl", "remesh": rec})
    assert "detail was limited to keep the run to a sensible time" in s and "4,800" in s
    calls.clear()
    _W, _G, rec2 = RM.remesh(V, F, tmp_path, hmax=2.0, hmin=0.01, thin_floor=0.01, timeout=60, exe="mmgs", target=None)
    assert len(calls) == 1 and "budget_limited" not in rec2   # asked-for detail: not held to the target


def test_a_refusal_by_a_time_limit_says_so():
    from meshpipeline.cad.alpha_wrap.words import CLOCK_REFUSED, refused_words
    assert CLOCK_REFUSED in refused_words("the wrap did not finish within 20 minutes", by_clock=True)
    assert CLOCK_REFUSED not in refused_words("this file is open surfaces")
