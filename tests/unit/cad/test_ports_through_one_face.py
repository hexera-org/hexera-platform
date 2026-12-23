# Responsibility: Verify INS-25 (cad_tessellate.held_to_declaration): a located declared port that no staged flat-face
# opening comes within NO_FACE_NEAR_WIDTHS of its own width - several ports through one flat face, staged as one
# opening at most - raises FlatFacesMissPort so the part's surface is staged; two openings both near a port are still
# the binder's to settle, and a port with an opening of its own binds as before. And that a block with two or three bores
# in one flat face is read from its triangles at the first try, every bore an opening, whatever the ports say of
# themselves (a place, or a size alone), while a port on no face at all stops with its place.
# Boundaries: the staged-openings records, and real blocks staged by internal_surface.stage_internal (no mesher).
from __future__ import annotations

import pytest

from meshpipeline.cad import cad_tessellate
from meshpipeline.cad.cad_tessellate import FlatFacesMissPort, held_to_declaration

NO_FACE_NEAR_WIDTHS = getattr(cad_tessellate, "NO_FACE_NEAR_WIDTHS", 2.0)
BOX = ([-0.1, -0.03, 0.0], [0.1, 0.03, 0.05])


def _rec(area_mm2, c_mm):
    return {"area": area_mm2 * 1e-6, "centroid": [v / 1000.0 for v in c_mm]}


def _port(name, d_mm, c_mm):
    import math
    return {"name": name, "area_m2": math.pi / 4.0 * d_mm * d_mm * 1e-6, "d_m": d_mm / 1000.0,
            "near_m": tuple(v / 1000.0 for v in c_mm)}


def _manifold_openings():
    # what the B-rep staging found on a manifold block (70969's kind): the side inlet, two of the top holes (one per
    # face it took) and the two end holes - not the other two holes of the top face
    return {"inlet": _rec(400.0, (0, 0, 0)), "outlet_1": _rec(78.5, (-20, -20, 50)),
            "outlet_2": _rec(78.5, (20, 20, 50)), "outlet_3": _rec(78.5, (-60, 0, 25)),
            "outlet_4": _rec(78.5, (60, 0, 25))}


def test_a_port_through_a_face_already_taken_stages_the_surface():
    """outlet_3's hole is in the top face beside outlet_1's: the nearest staged opening left is an end hole 51 mm
    (5 of its widths) away and the next 86 mm - not decisive, and nothing near. Old code returned quietly and the
    binder refused 'does not decisively pick one opening'."""
    declared = [_port("inlet", 22.6, (0, 0, 0)), _port("outlet_1", 10.0, (-20, -20, 50)),
                _port("outlet_2", 10.0, (20, 20, 50)), _port("outlet_3", 10.0, (-20, 20, 50)),
                _port("outlet_4", 10.0, (20, -20, 50))]
    with pytest.raises(FlatFacesMissPort, match="INS-25"):
        held_to_declaration(_manifold_openings(), declared, *BOX)


def test_two_openings_near_a_port_are_the_binders_to_settle():
    """A port standing between two staged openings 8 mm apart (within NO_FACE_NEAR_WIDTHS of its width): not
    decisive, but something is near - the binder says it, unchanged."""
    openings = {"inlet": _rec(400.0, (0, 0, 0)), "outlet_1": _rec(78.5, (-4, 0, 50)),
                "outlet_2": _rec(78.5, (4, 0, 50))}
    declared = [_port("inlet", 22.6, (0, 0, 0)), _port("outlet_1", 10.0, (0, 0, 50)),
                _port("outlet_2", 10.0, (0, 0, 50))]
    assert 4.0 < NO_FACE_NEAR_WIDTHS * 10.0
    held_to_declaration(openings, declared, *BOX)       # no raise


def test_ports_with_openings_of_their_own_bind_as_before():
    declared = [_port("inlet", 22.6, (0, 0, 0)), _port("outlet_1", 10.0, (-20, -20, 50)),
                _port("outlet_2", 10.0, (20, 20, 50)), _port("outlet_3", 10.0, (-60, 0, 25)),
                _port("outlet_4", 10.0, (60, 0, 25))]
    held_to_declaration(_manifold_openings(), declared, *BOX)


# ------------------------------------------------------------------------------------------------- real blocks
def _block(tmp_path, bores, cross=False):
    """A 60 x 20 x 40 mm block with 10 mm bores down through it at the x given; `cross`: they end in one bore along x."""
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from tests.unit.cad.test_flat_holes import _write
    shape = BRepPrimAPI_MakeBox(gp_Pnt(-30, -10, 0), 60.0, 20.0, 40.0).Shape()
    for x in bores:
        z = 10.0 if cross else -1.0
        shape = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0, z), gp_Dir(0, 0, 1)), 5.0, 45.0).Shape()).Shape()
    if cross:
        shape = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(-31, 0, 10), gp_Dir(1, 0, 0)), 6.0, 55.0).Shape()).Shape()
    return _write(shape, tmp_path / "block.step")


def _staged(tmp_path, step, ports):
    """Staged in a folder that holds the CAD file and nothing else: the part's triangles are made where they are read."""
    from tests.unit.cad.test_scout import _prepared

    from meshpipeline.cad.internal_surface import stage_internal
    return stage_internal(step, tmp_path, prepared=_prepared(step), intake_patches=[*ports, {"name": "wall", "type": "wall"}],
                          input_kind="body")


def _mouths(t):
    return sorted(tuple(round(v * 1000.0) + 0 for v in r["centroid"]) for r in t["openings"].values())


@pytest.mark.parametrize("placed", [True, False])
def test_two_bores_in_one_face_are_read_at_the_first_try(tmp_path, placed):
    ports = [{"name": n, "type": n.split("_")[0], "diameter_mm": 10.0, **({"near_mm": [x, 0.0, z]} if placed else {})}
             for n, x, z in (("inlet_a", -12.0, 40.0), ("outlet_a", -12.0, 0.0), ("inlet_b", 12.0, 40.0), ("outlet_b", 12.0, 0.0))]
    t = _staged(tmp_path, _block(tmp_path, (-12.0, 12.0)), ports)
    assert "same flat face" in t["facts"]["read_from_triangles"]
    assert _mouths(t) == [(-12, 0, 0), (-12, 0, 40), (12, 0, 0), (12, 0, 40)]


def test_three_bores_in_one_face_that_meet_in_one_channel(tmp_path):
    ports = [{"name": "inlet", "type": "inlet", "diameter_mm": 12.0, "near_mm": [-30.0, 0.0, 10.0]},
             *({"name": f"outlet_{k}", "type": "outlet", "diameter_mm": 10.0, "near_mm": [x, 0.0, 40.0]}
               for k, x in enumerate((-18.0, 0.0, 18.0), 1))]
    t = _staged(tmp_path, _block(tmp_path, (-18.0, 0.0, 18.0), cross=True), ports)
    assert "outlet_1, outlet_2, outlet_3" in t["facts"]["read_from_triangles"]
    assert _mouths(t) == [(-30, 0, 10), (-18, 0, 40), (0, 0, 40), (18, 0, 40)]


def test_one_bore_in_each_face_is_still_closed_on_the_cads_faces(tmp_path):
    ports = [{"name": "inlet", "type": "inlet", "diameter_mm": 10.0, "near_mm": [0.0, 0.0, 40.0]},
             {"name": "outlet", "type": "outlet", "diameter_mm": 10.0, "near_mm": [0.0, 0.0, 0.0]}]
    t = _staged(tmp_path, _block(tmp_path, (0.0,)), ports)
    assert "read_from_triangles" not in (t.get("facts") or {}) and _mouths(t) == [(0, 0, 0), (0, 0, 40)]


def test_a_port_on_no_face_stops_with_its_place():
    from meshpipeline.cad.cad_tessellate import PortOnNoFace, select_declared_openings
    faces = [(0, 1.1e-3, (0.0, 0.0, 0.04), None), (1, 1.1e-3, (0.0, 0.0, 0.0), None), (2, 9e-3, (0.03, 0.0, 0.02), None)]
    with pytest.raises(PortOnNoFace, match="matches none") as got:
        select_declared_openings(faces, [_port("inlet", 37.4, (0, 0, 40)), _port("outlet", 4.0, (5, 6, 7))])
    assert got.value.at_mm == [[5.0, 6.0, 7.0]] and "State" not in str(got.value)


def test_ports_of_one_face_are_measured_over_all_the_holes_at_once():
    hole = {"area_m2": 7.854e-5, "wh_m": (0.01, 0.01), "normal": (0.0, 0.0, 1.0)}
    top = [{**hole, "centroid": (x, 0.0, 0.04)} for x in (-0.012, 0.012)]
    sized = [{"name": n, "area_m2": 7.854e-5, "near_m": None, "d_m": 0.01} for n in ("a", "b")]
    through = cad_tessellate.ports_through_one_face
    assert through(sized, {0: top}, {0: 1e-3}) == ["a", "b"]
    # each can have a face of its own (a flange with a bore, and its bolt holes, at either end)
    assert through(sized, {0: top, 1: top}, {0: 1e-3, 1: 1e-3}) == []
    # two counterbored holes: each port has the step inside its own hole as well as the face above
    step = {k: [{**hole, "centroid": (x, 0.0, 0.034)}] for k, x in ((1, -0.012), (2, 0.012))}
    placed = [{"name": n, "area_m2": 7.854e-5, "near_m": (x, 0.0, 0.04)} for n, x in (("a", -0.012), ("b", 0.012))]
    assert through(placed, {0: top, **step}, {}) == [] and through(placed, {0: top}, {}) == ["a", "b"]
    assert through(placed, {0: top, **step}, {}, nearest=True) == ["a", "b"]
    # one port of a size no hole has says nothing of the others
    assert through([sized[0], {"name": "c", "area_m2": 1.0, "near_m": None}], {0: top}, {0: 1e-3}) == []
