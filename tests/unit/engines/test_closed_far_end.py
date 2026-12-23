"""INS-26: a hole the user or Opus closed is no opening's own mouth, the far end of a bore straight through the part too;
a chamber's inner edge on an opening's axis still is, and an end nobody closed is told as open."""
from __future__ import annotations

import json
import math

import pytest

pytest.importorskip("OCP")

from meshpipeline.engines.bodyfit import fluid_solid as FS  # noqa: E402

R = 0.006


def _cyl(p, d, r, h):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*p), gp_Dir(*d)), r, h).Shape()


def _block(*tools, size=0.04):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    s = BRepPrimAPI_MakeBox(size, size, size).Shape()
    for t in tools:
        s = BRepAlgoAPI_Cut(s, t).Shape()
    return s


def _tee():
    """A bore straight through the block, and one from the top into it."""
    return _block(_cyl((0, .02, .015), (1, 0, 0), R, .04), _cyl((.02, .02, .015), (0, 0, 1), R, .025))


def _elbow(third=True):
    """A bore from one side into the middle, one from the top, and a third from the side at right angles to both."""
    extra = [_cyl((.02, 0, .015), (0, 1, 0), R, .02)] if third else []
    return _block(_cyl((.02, .02, .015), (1, 0, 0), R, .02), _cyl((.02, .02, .015), (0, 0, 1), R, .025), *extra)


def _chamber(opposite=True):
    """A closed chamber with an opening at one side, one at the top, and one more across the chamber from the first."""
    extra = [_cyl((0, .02, .02), (1, 0, 0), R, .012)] if opposite else []
    return _block(_cyl((.01, .02, .02), (1, 0, 0), .012, .02), _cyl((.02, .02, .02), (1, 0, 0), R, .02),
                  _cyl((.02, .02, .02), (0, 0, 1), .005, .02), *extra)


def _port(name, role, c, n, r=R):
    c, n = [float(v) for v in c], [float(v) for v in n]
    a, b = [(0, 1, 0), (0, 0, 1)] if abs(n[0]) > .5 else [(1, 0, 0), (0, 1, 0)]
    rim = [[c[i] + r * (math.cos(t) * a[i] + math.sin(t) * b[i]) for i in range(3)]
           for t in [2 * math.pi * k / 48 for k in range(48)]]
    return {"name": name, "role": role, "centroid": c, "normal": n, "area": math.pi * r * r, "rim": rim}


def _fluid(shape, ports, tmp_path, closed=()):
    from OCP.BRepTools import BRepTools
    p = tmp_path / "part.brep"
    BRepTools.Write_s(shape, str(p))
    return FS.build({"cad": str(p), "to_metres": 1.0, "ports": ports, "closed_at_m": list(closed)},
                    tmp_path)


SIDE = ("away", "outlet", (.04, .02, .015), (1, 0, 0))
TOP = ("supply", "inlet", (.02, .02, .04), (0, 0, 1))


def test_the_far_end_of_a_straight_bore_is_closed_where_it_was_closed_and_told_where_it_was_not(tmp_path):
    open_end = _fluid(_tee(), [_port(*TOP), _port(*SIDE)], tmp_path)
    assert not open_end["ok"] and open_end["problem"]["kind"] == "leak"
    rec = _fluid(_tee(), [_port(*TOP), _port(*SIDE)], tmp_path, closed=[(0, .02, .015)])
    assert rec["ok"], json.dumps({k: rec.get(k) for k in ("why", "words", "problem", "notes")}, default=str)[:600]
    ends = [s["centroid"] for s in rec["sealed_at"]]
    assert any(math.dist(c, (0, .02, .015)) < 5e-4 for c in ends), ends


def test_a_part_of_one_body_with_a_closed_opening_gets_its_fluid(tmp_path):
    rec = _fluid(_elbow(), [_port(*TOP), _port(*SIDE)], tmp_path)
    assert rec["ok"], json.dumps({k: rec.get(k) for k in ("why", "words", "problem", "notes")}, default=str)[:600]
    assert rec["holes_sealed"] >= 1


@pytest.mark.parametrize("opposite", [True, False])
def test_a_chambers_inner_edge_is_never_closed_over_the_opening_behind_it(tmp_path, opposite):
    ports = [_port("away", "outlet", (.04, .02, .02), (1, 0, 0)), _port("supply", "inlet", (.02, .02, .04), (0, 0, 1), .005)]
    rec = _fluid(_chamber(opposite), ports, tmp_path, closed=[(0, .02, .02)] if opposite else [])
    assert rec["ok"], json.dumps({k: rec.get(k) for k in ("why", "words", "problem", "notes")}, default=str)[:600]
    assert not any(math.dist(s["centroid"], (.03, .02, .02)) < 5e-4 for s in rec["sealed_at"]), rec["sealed_at"]
    assert rec["volume_m3"] > math.pi * .012 ** 2 * .02


@pytest.mark.parametrize("closed", [[(0, .02, .015)], []])
def test_the_staged_wall_closes_the_far_end_too(tmp_path, closed):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt, gp_Trsf

    from meshpipeline.cad.cad_tessellate import tessellate_internal
    from meshpipeline.contracts.coordinate_state import from_occ_transfer
    from meshpipeline.contracts.geometry_units import GeometryInterpretation, LengthUnit, ResolutionBasis
    from meshpipeline.engines.port_binding import declaration_targets
    in_mm = gp_Trsf()
    in_mm.SetScale(gp_Pnt(0, 0, 0), 1000.0)
    p = tmp_path / "part.brep"
    BRepTools.Write_s(BRepBuilderAPI_Transform(_tee(), in_mm, True).Shape(), str(p))
    ports = declaration_targets([{"name": n, "type": r, "near_mm": [1000 * v for v in c], "diameter_mm": 2000 * R}
                                 for n, r, c, _k in (TOP, SIDE)])
    mm = from_occ_transfer(GeometryInterpretation(
        interpretation_id="t", owner_id="t", geometry_source_id="t", unit=LengthUnit.millimetre, scale_to_metres=0.001,
        basis=ResolutionBasis.file_declared, evidence="mm"), LengthUnit.millimetre)
    out = tessellate_internal(p, tmp_path / "out", prepared=mm, declared_ports=ports, closed_at=closed)
    seals = [s["centroid"] for s in out["sealed"]["undeclared_openings"]]
    assert any(math.dist(c, (0, .02, .015)) < 5e-4 for c in seals) is bool(closed), out["sealed"]


def test_the_places_closed_on_the_card_reach_the_job(tmp_path):
    from meshpipeline.engines.workspace_facts import CLOSED_HOLES_FILE, closed_places_m
    assert closed_places_m(tmp_path) == []
    (tmp_path / CLOSED_HOLES_FILE).write_text(json.dumps([{"name": "outlet_2", "near_mm": [0, 20, 15], "diameter_mm": 12}]))
    assert closed_places_m(tmp_path) == [pytest.approx([0.0, .02, .015])]
