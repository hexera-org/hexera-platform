"""INS-50 / INS-51: the fluid of an internal flow built as one closed CAD solid (engines/bodyfit/fluid_solid.py),
on small synthetic parts: a straight pipe, a tee, a bend, a mouth that is not flat, a side hole that must be
sealed, a closed valve (two fluids) and a part with one opening."""
from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("OCP")

from meshpipeline.engines.bodyfit import fluid_solid as FS  # noqa: E402

R_IN, R_OUT, L = 0.010, 0.012, 0.100


def _cyl(r, h, p=(0, 0, 0), d=(0, 0, 1)):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*p), gp_Dir(*d)), r, h).Shape()


def _cut(a, b):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    return BRepAlgoAPI_Cut(a, b).Shape()


def _fuse(a, b):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    return BRepAlgoAPI_Fuse(a, b).Shape()


def _write(shape, tmp_path, name="part.brep"):
    from OCP.BRepTools import BRepTools
    p = tmp_path / name
    BRepTools.Write_s(shape, str(p))
    return p


def _circle(c, n, r, k=48):
    c, n = np.asarray(c, float), np.asarray(n, float)
    n = n / np.linalg.norm(n)
    a = np.cross(n, [1, 0, 0] if abs(n[0]) < 0.9 else [0, 1, 0])
    a /= np.linalg.norm(a)
    b = np.cross(n, a)
    t = np.linspace(0, 2 * math.pi, k, endpoint=False)
    return (c + r * (np.cos(t)[:, None] * a + np.sin(t)[:, None] * b)).tolist()


def _port(name, role, c, n, r=R_IN):
    return {"name": name, "role": role, "centroid": list(c), "normal": list(n), "area": math.pi * r * r,
            "rim": _circle(c, n, r)}


def _job(cad, ports, *, volume=None, interior=None, **kw):
    return {"cad": str(cad), "scale": 1.0, "ports": ports, "staged_volume_m3": volume,
            "interior_point": interior, "parallel": False, **kw}


def _tube(length=L, p=(0, 0, 0), d=(0, 0, 1)):
    return _cut(_cyl(R_OUT, length, p, d), _cyl(R_IN, length, p, d))


def test_straight_pipe_is_one_fluid_with_both_caps_on_the_part_loops(tmp_path):
    cad = _write(_tube(), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, volume=math.pi * R_IN ** 2 * L, interior=(0, 0, L / 2)), tmp_path)
    assert rec["ok"], rec
    assert rec["fluid_volumes"] == 1
    assert rec["caps_loop"] == 2 and rec["caps_disc"] == 0
    assert {c["name"] for c in rec["caps"]} == {"inlet", "outlet"}
    assert all(c["faces"] >= 1 for c in rec["caps"])
    assert rec["volume_m3"] == pytest.approx(math.pi * R_IN ** 2 * L, rel=1e-3)
    assert (tmp_path / FS.BREP_FILE).exists()


def test_a_fluid_the_staged_wall_disagrees_with_is_kept_aside_whole_for_the_wrap_to_weigh(tmp_path):
    # INT-tmp27: the staged wall's volume 40x the pipe's bore (it bounded something else): the solid is refused as
    # before, but written aside with every record field, so the inside wrap can arbitrate
    cad = _write(_tube(), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, volume=40 * math.pi * R_IN ** 2 * L, interior=(0, 0, L / 2)), tmp_path)
    assert not rec["ok"] and rec["code"] == "volume_off" and rec["held_brep"] == FS.HELD_BREP
    assert (tmp_path / FS.HELD_BREP).exists() and not (tmp_path / FS.BREP_FILE).exists()
    assert {c["name"] for c in rec["caps"]} == {"inlet", "outlet"} and rec["fluid_volumes"] == 1


def test_the_solids_own_boundary_is_written_by_patch_for_the_checks(tmp_path):
    # INT-tmp27: the run that meshes the kernel's solid is checked against the solid's own faces
    import json

    from meshpipeline.cad.stl_io import read_stl_solids
    from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY, closed_volume, write_solid_boundary
    cad = _write(_tube(), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, volume=math.pi * R_IN ** 2 * L, interior=(0, 0, L / 2)), tmp_path)
    (tmp_path / FS.RECORD_FILE).write_text(json.dumps(rec, default=float))
    assert write_solid_boundary(tmp_path, "pipe_wall")
    solids = read_stl_solids(tmp_path / FLUID_BOUNDARY)
    assert set(solids) == {"pipe_wall", "inlet", "outlet"}
    tris = np.concatenate([np.asarray(v, float).reshape(-1, 3, 3) for v in solids.values()])
    assert abs(closed_volume(tris)) == pytest.approx(math.pi * R_IN ** 2 * L, rel=0.02)


def test_tee_has_three_openings_on_one_fluid(tmp_path):
    outer = _fuse(_cyl(R_OUT, L, (-L / 2, 0, 0), (1, 0, 0)), _cyl(R_OUT, L / 2, (0, 0, 0), (0, 1, 0)))
    inner = _fuse(_cyl(R_IN, L, (-L / 2, 0, 0), (1, 0, 0)), _cyl(R_IN, L / 2, (0, 0, 0), (0, 1, 0)))
    cad = _write(_cut(outer, inner), tmp_path)
    ports = [_port("inlet", "inlet", (-L / 2, 0, 0), (-1, 0, 0)),
             _port("out_a", "outlet", (L / 2, 0, 0), (1, 0, 0)),
             _port("out_b", "outlet", (0, L / 2, 0), (0, 1, 0))]
    rec = FS.build(_job(cad, ports, interior=(0, 0, 0)), tmp_path)
    assert rec["ok"], rec
    # the junction may come out as two volumes sharing a face: still one fluid (a face two fluid volumes share
    # is never material)
    assert rec["fluid_volumes"] >= 1
    assert {c["name"] for c in rec["caps"]} == {"inlet", "out_a", "out_b"}
    assert rec["volume_m3"] > math.pi * R_IN ** 2 * L


def test_bend_meshes_between_its_two_ends(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    Rb = 0.05
    ax = gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    part = _cut(BRepPrimAPI_MakeTorus(ax, Rb, R_OUT, math.pi / 2).Shape(),
                BRepPrimAPI_MakeTorus(ax, Rb, R_IN, math.pi / 2).Shape())
    cad = _write(part, tmp_path)
    ports = [_port("inlet", "inlet", (Rb, 0, 0), (0, -1, 0)), _port("outlet", "outlet", (0, Rb, 0), (-1, 0, 0))]
    want = math.pi * R_IN ** 2 * (math.pi / 2 * Rb)
    rec = FS.build(_job(cad, ports, volume=want), tmp_path)
    assert rec["ok"], rec
    assert rec["volume_m3"] == pytest.approx(want, rel=1e-2)


def test_a_mouth_that_is_not_flat_is_still_capped(tmp_path):
    # the outlet end cut by a cross cylinder: a saddle-shaped rim, no plane spans it
    Rc = 0.03
    tube = _tube(L + 0.02)
    cutter = _cyl(Rc, 0.2, (-0.1, 0, L + Rc), (1, 0, 0))
    part = _cut(tube, cutter)
    cad = _write(part, tmp_path)
    t = np.linspace(0, 2 * math.pi, 64, endpoint=False)
    x, y = R_IN * np.cos(t), R_IN * np.sin(t)
    z = L + Rc - np.sqrt(Rc ** 2 - y ** 2)
    rim = np.c_[x, y, z].tolist()
    out = {"name": "outlet", "role": "outlet", "centroid": [0, 0, float(z.mean())], "normal": [0, 0, 1],
           "area": math.pi * R_IN ** 2, "rim": rim}
    rec = FS.build(_job(cad, [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), out]), tmp_path)
    assert rec["ok"], rec
    # INS-52: the saddle is capped by a filling surface on the part's own loop - it cuts nothing and closes the fluid
    assert rec["caps_filling"] == 1 and rec["caps_disc"] == 0, rec
    want = math.pi * R_IN ** 2 * L
    assert want < rec["volume_m3"] < want + math.pi * R_IN ** 2 * 0.003


def _slot_part():
    """A tube closed at the top, its outlet a slot through the curved side wall (rim on the outer cylinder)."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    b, a = 0.004, 0.010
    body = _cut(_cyl(R_OUT, L), _cyl(R_IN, L - 0.005))
    slot = BRepPrimAPI_MakeBox(gp_Pnt(-b, 0.0, L / 2 - a), gp_Pnt(b, 0.05, L / 2 + a)).Shape()
    part = _cut(body, slot)
    ys = math.sqrt(R_OUT ** 2 - b ** 2)
    x = np.linspace(-b, b, 17)
    z = np.linspace(L / 2 - a, L / 2 + a, 33)
    y_arc = np.sqrt(R_OUT ** 2 - x ** 2)
    rim = np.vstack([np.c_[x, y_arc, np.full_like(x, L / 2 - a)], np.c_[x, y_arc, np.full_like(x, L / 2 + a)],
                     np.c_[np.full_like(z, -b), np.full_like(z, ys), z], np.c_[np.full_like(z, b), np.full_like(z, ys), z]])
    out = {"name": "outlet", "role": "outlet", "centroid": [0.0, float(y_arc.mean()), L / 2], "normal": [0, 1, 0],
           "area": 4 * a * b, "rim": rim.tolist()}
    return part, out, (b, a)


def test_a_slot_through_a_curved_wall_is_capped_on_its_own_loop(tmp_path):
    part, out, (b, a) = _slot_part()
    cad = _write(part, tmp_path)
    rec = FS.build(_job(cad, [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), out]), tmp_path)
    assert rec["ok"], rec
    assert rec["caps_filling"] == 1 and rec["caps_disc"] == 0, rec
    assert rec["holes_sealed"] == 0
    # the bore plus the slot through the wall, no more (the cap neither cuts the passage nor bulges out)
    bore = math.pi * R_IN ** 2 * (L - 0.005)
    assert bore < rec["volume_m3"] < bore + 4 * a * b * (R_OUT - R_IN) * 1.6


def test_a_cap_that_cuts_the_passage_is_refused():
    from OCP.BRepTools import BRepTools
    tube = _tube()
    edges_wire = FS._disc({"name": "x", "centroid": [0, 0, L / 2], "normal": [0, 0, 1], "area": 0.0,
                           "rim": _circle((0, 0, L / 2), (0, 0, 1), 1.2 * R_OUT)})
    wire = BRepTools.OuterWire_s(edges_wire)
    size = 2 * 1.5 * R_OUT
    fault = FS.cap_fault(edges_wire, wire, FS._boxed(FS._explore(tube, "face")), size)
    assert "cuts the passage" in fault
    # the same disc away from the tube meets nothing
    assert FS.cap_fault(edges_wire, wire, FS._boxed(FS._explore(_tube(p=(0.1, 0, 0)), "face")), size) == ""


def test_a_gap_in_the_wall_is_found_where_the_fill_escapes(tmp_path):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    g = 0.004
    comp = TopoDS_Compound()
    bld = BRep_Builder()
    bld.MakeCompound(comp)
    bld.Add(comp, _tube(L / 2 - g / 2))
    bld.Add(comp, _tube(L / 2 - g / 2, (0, 0, L / 2 + g / 2)))
    cad = _write(comp, tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, leak_cells=400_000), tmp_path)
    assert not rec["ok"] and rec["code"] == "leak", rec
    pb = rec["problem"]
    assert pb["kind"] == "leak" and pb["users_to_settle"] and pb["inlet"] == "inlet"
    assert abs(pb["at_mm"][2] - L / 2 * 1000) < 15.0, pb
    assert "inlet" in pb["words"] and "mm" in pb["words"]


def test_leak_offer_reads_against_the_users_leak_size():
    words, size = FS.leak_offer(0.8, 0.0)
    assert size == 1.0 and "1 mm" in words
    words, size = FS.leak_offer(0.8, 2.0)
    assert size is None and "your leak size" in words
    words, size = FS.leak_offer(None, 0.0)
    assert size is None and "missing" in words
    assert FS.nice_up(0.37) == 0.4 and FS.nice_up(1.2) == 1.5 and FS.nice_up(7.2) == 7.5 and FS.nice_up(7.0) == 7.0


def test_overlapping_bodies_are_found():
    a = _cyl(R_OUT, 0.06)
    b = _cyl(R_OUT, 0.06, (0, 0, 0.04))
    n, at = FS._overlap([a, b], 0.1)
    assert n == 2 and 0.04 < at[2] < 0.06
    assert FS._overlap([a, _cyl(R_OUT, 0.03, (0, 0, 0.07))], 0.1) is None


def test_a_side_hole_is_sealed_as_wall(tmp_path):
    part = _cut(_tube(), _cyl(0.002, 0.05, (0, 0, L / 2), (1, 0, 0)))
    cad = _write(part, tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, interior=(0, 0, L / 2)), tmp_path)
    assert rec["ok"], rec
    assert rec["holes_sealed"] >= 1
    assert rec["volume_m3"] == pytest.approx(math.pi * R_IN ** 2 * L, rel=2e-2)


def test_a_closed_valve_gives_two_fluids_and_steps_aside(tmp_path):
    wall = 0.005
    inner = _fuse(_cyl(R_IN, L / 2 - wall / 2), _cyl(R_IN, L / 2 - wall / 2, (0, 0, L / 2 + wall / 2)))
    cad = _write(_cut(_cyl(R_OUT, L), inner), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports), tmp_path)
    assert not rec["ok"]
    assert rec["code"] == "two_fluids"
    assert "inlet" in rec["words"] and "outlet" in rec["words"] and "standard mesher" not in rec["words"]
    # INS-53: the stage is told which inlet does not reach which outlet
    pb = rec["problem"]
    assert pb["kind"] == "not_connected" and pb["inlet"] == "inlet" and pb["not_reached"] == ["outlet"]
    assert pb["words"].startswith("Inlet does not reach outlet")
    # ...and where: the two spaces come nearest at the valve, the part 5 mm thick between them
    assert pb["wall_mm"] == pytest.approx(wall * 1000.0, rel=0.05)
    assert abs(pb["at_mm"][2] - L / 2 * 1000.0) < 1.0


def test_a_passage_cut_into_volumes_by_faces_across_it_is_still_one_fluid(tmp_path):
    # INS-53: two faces across the bore cut it into three volumes, the middle one with no opening of its own; the
    # fill read inlet and outlet as separate spaces (136497 on the CFD board, where today's mesher meshes one space)
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from OCP.TopoDS import TopoDS_Compound
    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    b.Add(comp, _tube())
    for z in (L / 3, 2 * L / 3):
        b.Add(comp, BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)),
                                            -1.1 * R_IN, 1.1 * R_IN, -1.1 * R_IN, 1.1 * R_IN).Face())
    cad = _write(comp, tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports), tmp_path)
    assert rec["ok"], rec
    assert rec["bridging_volumes"] == 1
    assert rec["volume_m3"] == pytest.approx(math.pi * R_IN ** 2 * L, rel=2e-2)


def test_one_opening_steps_aside_before_any_boolean(tmp_path):
    cad = _write(_tube(), tmp_path)
    rec = FS.build(_job(cad, [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1))]), tmp_path)
    assert not rec["ok"] and rec["code"] == "too_few_ports"


def test_too_many_faces_steps_aside_on_planned_work(tmp_path):
    cad = _write(_tube(), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, max_faces=2), tmp_path)
    assert not rec["ok"] and rec["code"] == "too_big"


def test_rim_of_a_lid_is_its_open_edges():
    tris = np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[1, 0, 0], [1, 1, 0], [0, 1, 0]]], float)
    rim = FS.rim_of(tris)
    assert len(rim) == 4 * 5
    assert FS.extent(rim) == pytest.approx(math.sqrt(2.0))


def test_components_and_volume_band():
    assert FS.components(3, [(0, 1)]) == [[0, 1], [2]]
    assert FS.volume_agrees(1.0, 1.5) and not FS.volume_agrees(1.0, 3.0) and FS.volume_agrees(1.0, None)


def _slit_outlet(slit: float, w: float = 0.002):
    """The outlet of a tube whose end has a slit of depth `slit` cut down its side: the staged lid's rim runs round the
    mouth and down both sides of the slit (its centre a little below the mouth, as a lid over both lies)."""
    mouth = [p for p in _circle((0, 0, L), (0, 0, 1), R_IN, 96) if not (abs(p[0]) < w / 2 and p[1] > 0)]
    y = math.sqrt(R_IN ** 2 - (w / 2) ** 2)
    z = np.linspace(L - slit, L, 12)
    sides = [[s * w / 2, y, float(zz)] for s in (-1, 1) for zz in z]
    rim = mouth + sides + [[float(x), y, L - slit] for x in np.linspace(-w / 2, w / 2, 5)]
    cz = (math.pi * R_IN ** 2 * L + w * slit * (L - slit / 2)) / (math.pi * R_IN ** 2 + w * slit)
    return {"name": "outlet", "role": "outlet", "centroid": [0.0, 0.0, cz], "normal": [0, 0, 1],
            "area": math.pi * R_IN ** 2 + w * slit, "rim": rim}


def test_a_disc_deeper_than_a_tenth_of_the_opening_is_not_the_opening():
    # INT-tmp38: a flat mouth's disc sits DISC_INSET inside it; a rim that dips half the bore down a slit puts the
    # disc below all of it
    flat = _port("outlet", "outlet", (0, 0, L), (0, 0, 1))
    assert FS.disc_depth(flat) == pytest.approx(FS.DISC_INSET, rel=1e-6)
    assert FS.disc_depth(_slit_outlet(0.01 * R_IN)) <= FS.DISC_DEPTH_MAX
    assert FS.disc_depth(_slit_outlet(R_IN)) > FS.DISC_DEPTH_MAX


def test_a_deep_disc_stops_the_build_on_that_opening_and_a_shallow_one_still_builds(tmp_path, monkeypatch):
    # INT-tmp38: no loop found on either rim, so both caps are discs. A disc below a slit half a bore deep would end
    # the passage short of the mouth (a slit along a part's outlet: 29% of the fluid and 7 mm of its bore cut off) - the
    # build stops on that cap before any boolean, and the run meshes the staged wall with its own lid (INT-tmp15)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    monkeypatch.setattr(FS, "_rim_loop", lambda *_a: (None, "", "no closed loop along the rim"))
    inlet = _port("inlet", "inlet", (0, 0, 0), (0, 0, -1))
    slit = R_IN
    part = _cut(_tube(), BRepPrimAPI_MakeBox(gp_Pnt(-0.001, 0.0, L - slit), gp_Pnt(0.001, 2 * R_OUT, L + 0.01)).Shape())
    rec = FS.build(_job(_write(part, tmp_path), [inlet, _slit_outlet(slit)], interior=(0, 0, L / 2)), tmp_path)
    assert not rec["ok"] and rec["code"] == "port_off_fluid", rec
    assert set(rec["disc_too_deep"]) == {"outlet"} and rec["problem"]["rule"] == FS.RULE_DISC_DEPTH
    assert rec["problem"]["openings"] == ["outlet"] and "volumes" not in rec
    assert not (tmp_path / FS.BREP_FILE).exists()
    # the same tube with a flat mouth: its disc just inside builds as before
    flat = _port("outlet", "outlet", (0, 0, L), (0, 0, 1))
    rec = FS.build(_job(_write(_tube(), tmp_path, "flat.brep"), [inlet, flat], interior=(0, 0, L / 2)), tmp_path)
    assert rec["ok"], rec
    assert rec["caps_disc"] == 2 and "disc_too_deep" not in rec
    assert rec["volume_m3"] == pytest.approx(math.pi * R_IN ** 2 * L, rel=0.02)


def test_a_thin_walled_throat_is_capped_on_the_bores_loop_not_the_metals_outer_crease(tmp_path):
    # INS-52, 139975 on the board: a funnel ending in a tube 8 mm bore, 0.5 mm wall; the inlet declared at the throat
    # with the outer crease's 9 mm rim. That loop's cap cuts the metal; the next loop in the plane - the bore's - is
    # the fluid's mouth, so the cap sits at the throat (it was a disc 0.27 mm inside it)
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    r, t, h, H = 0.004, 0.0005, 0.012, 0.020
    ax = gp_Ax2(gp_Pnt(0, 0, -H), gp_Dir(0, 0, 1))
    funnel = _cut(BRepPrimAPI_MakeCone(ax, 0.020 + t, r + t, H).Shape(), BRepPrimAPI_MakeCone(ax, 0.020, r, H).Shape())
    tube = _cut(_cyl(r + t, h), _cyl(r, h))
    cad = _write(_fuse(funnel, tube), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1), r=r + t), _port("outlet", "outlet", (0, 0, h), (0, 0, 1), r=r)]
    rec = FS.build(_job(cad, ports, interior=(0, 0, h / 2)), tmp_path)
    assert rec["ok"], rec
    assert rec["caps_disc"] == 0 and rec["caps_loop"] == 2, rec
    assert rec["volume_m3"] == pytest.approx(math.pi * r * r * h, rel=2e-3)


def _duct(w, h, length, wall):
    """A rectangular duct along z with a flange round its mouth at z = 0, each a body of its own, the flange's bore in
    line with the duct's."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    def box(a, b, z0, z1):
        return BRepPrimAPI_MakeBox(gp_Pnt(-a / 2, -b / 2, z0), gp_Pnt(a / 2, b / 2, z1)).Shape()
    long = _cut(box(w + 2 * wall, h + 2 * wall, 0.0, length), box(w, h, -1.0, length + 1.0))
    flange = _cut(box(1.8 * w, 1.2 * h, 0.0, wall), box(w + 2 * wall, h + 2 * wall, -1.0, 1.0))
    return long, flange


def _lid(w, h, z, out):
    c = [[-w / 2, -h / 2, z], [w / 2, -h / 2, z], [w / 2, h / 2, z], [-w / 2, h / 2, z]]
    tris = np.array([[c[0], c[1], c[2]], [c[0], c[2], c[3]]])
    return {"centroid": [0.0, 0.0, z], "normal": [0.0, 0.0, out], "area": w * h, "rim": FS.rim_of(tris).tolist(),
            "lid": tris.tolist()}


def _together(*shapes):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    comp, bld = TopoDS_Compound(), BRep_Builder()
    bld.MakeCompound(comp)
    for s in shapes:
        bld.Add(comp, s)
    return comp


def test_a_rectangular_mouth_is_capped_on_its_own_loop_not_a_strip_beside_it(tmp_path):
    # a duct elbow on dev-areen: its lids have a point at each corner only, so no straight side of the mouth was near
    # one; the loop taken was the end of the flange, 600 mm2 for an opening of 97,399, nothing was closed, and the
    # kernel's 107 s were thrown away
    w, h, length = 0.40, 0.25, 0.6
    cad = _write(_together(*_duct(w, h, length, 0.002)), tmp_path)
    ports = [{"name": "inlet", "role": "inlet", **_lid(w, h, 0.0, -1.0)},
             {"name": "outlet", "role": "outlet", **_lid(w, h, length, 1.0)}]
    rec = FS.build(_job(cad, ports, interior=(0, 0, length / 2)), tmp_path)
    assert rec["ok"], rec
    assert rec["caps_loop"] == 2 and rec["caps_disc"] == 0, rec
    assert rec["volume_m3"] == pytest.approx(w * h * length, rel=1e-9)
    assert [c["area_m2"] for c in rec["caps"]] == pytest.approx([w * h, w * h], rel=1e-9)


def test_a_mouth_two_bodies_share_is_one_loop(tmp_path):
    # two pipes end to end in one ring of edges, each body with its own copy: a loop joined from both goes out along
    # one and back along the other, round nothing
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle
    a, b = _tube(L / 2), _tube(L / 2, p=(0, 0, L / 2))
    rings = [(e, s) for sh in (a, b) for e in FS._explore(sh, "edge") for s in [FS._edge_samples(e)]
             if s is not None and np.allclose(s[:, 2], L / 2) and BRepAdaptor_Curve(e).GetType() == GeomAbs_Circle]
    assert len(rings) == 4                                  # the bore's and the outside's, once per body
    assert len(FS._once(rings, 1e-6)) == 2


def test_with_no_fluid_among_the_volumes_no_point_is_tried(tmp_path, monkeypatch):
    # the openings and the faces close nothing: every volume is the part's own metal, told by one point of each
    cad = _write(_cut(_tube(), _cyl(0.4 * R_IN, 3 * R_OUT, (0, 0, L / 2), (1, 0, 0))), tmp_path)
    monkeypatch.setattr(FS, "_seals", lambda *a: [])
    monkeypatch.setattr(FS, "_overlap", lambda *a: None)
    asked = []
    real = FS._Within.__call__
    monkeypatch.setattr(FS._Within, "__call__", lambda self, i, pt: asked.append(i) or real(self, i, pt))
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, interior=(0, 0, L / 2)), tmp_path)
    assert not rec["ok"] and rec["code"] == "leak", rec
    assert len(asked) < 40, len(asked)


def test_the_step_says_how_far_it_is_and_leaves_nothing_behind(tmp_path, capsys):
    cad = _write(_tube(), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]
    seen = []
    real = FS._Doing.__call__

    def said(self, step, done=0, of=0, port=None, **kw):
        real(self, step, done, of, port, **kw)
        seen.append((step, (tmp_path / FS.DOING_FILE).exists()))
    FS._Doing.__call__, was = said, real
    try:
        rec = FS.build(_job(cad, ports, interior=(0, 0, L / 2)), tmp_path)
    finally:
        FS._Doing.__call__ = was
    assert rec["ok"], rec
    assert [s for s, _ in seen][:2] == ["read", "lids"] and {"holes", "close", "spaces", "write"} <= {s for s, _ in seen}
    assert all(there for _s, there in seen) and not (tmp_path / FS.DOING_FILE).exists()
    out = capsys.readouterr().out
    assert "putting a lid on each opening: 0 of 2" in out and "closing the part's 4 faces with its 2 lids" in out


def test_an_opening_the_fluid_does_not_reach_is_told_with_what_lies_behind_it(tmp_path):
    # the pipe carries fluid; a second outlet marked on a blind end of the metal, a third on a tube beside the pipe that is
    # open at its other end, a fourth on a can in two pieces with a 2 mm slit between them: nothing behind the first, open
    # space behind the second, and the last gets out at its slit
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    block = BRepPrimAPI_MakeBox(gp_Pnt(0.05, -0.02, 0.0), gp_Pnt(0.09, 0.02, 0.04)).Shape()
    side = _tube(0.05, p=(0.2, 0, 0))
    cup = _fuse(_tube(0.02, p=(0.3, 0, 0)), _cyl(R_OUT, 0.002, p=(0.3, 0, -0.002)))
    cad = _write(_together(_tube(), block, side, cup, _tube(0.028, p=(0.3, 0, 0.022))), tmp_path)
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1)),
             _port("blind", "outlet", (0.07, 0, 0.04), (0, 0, 1)), _port("open", "outlet", (0.2, 0, 0.05), (0, 0, 1)),
             _port("slit", "outlet", (0.3, 0, 0.05), (0, 0, 1))]
    rec = FS.build(_job(cad, ports, interior=(0, 0, L / 2)), tmp_path)
    assert not rec["ok"] and rec["code"] == "port_off_fluid", rec
    behind = {b["openings"][0]: b for b in rec["problem"]["behind"]}
    assert set(behind) == {"blind", "open", "slit"} and behind["blind"].get("metal") is True and behind["open"].get("wide") is True
    x, y, z = behind["slit"]["at_mm"]
    assert math.hypot(x - 300.0, y) < 1000 * R_OUT + 2.0 and z == pytest.approx(21.0, abs=1.5)      # (a slit all round: its middle)
    assert behind["slit"]["gap_mm"] == pytest.approx(2.0, abs=1.0)
    assert "blind opens onto the part's own material" in rec["words"]
    assert "the space behind slit is open to the outside: it gets out at about" in rec["words"]
    assert "the space behind open is open to the outside, by a way as wide as the opening" in rec["words"]


def test_an_overlap_is_told_with_what_was_found(tmp_path):
    # two bodies share a corner, and an opening is marked on solid metal: both are said, with both places
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    a = BRepPrimAPI_MakeBox(gp_Pnt(0.05, -0.02, 0.0), gp_Pnt(0.09, 0.02, 0.04)).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(0.08, 0.01, 0.0), gp_Pnt(0.12, 0.05, 0.03)).Shape()
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1)),
             _port("blind", "outlet", (0.065, 0, 0.04), (0, 0, 1))]
    rec = FS.build(_job(_write(_together(_tube(), a, b), tmp_path), ports, interior=(0, 0, L / 2)), tmp_path)
    assert rec["code"] == "overlap" and rec["problem"]["found"] == "port_off_fluid", rec
    assert "2 bodies of your part overlap" in rec["words"] and "blind opens onto the part's own material" in rec["words"]
    assert rec["problem"]["at_mm"] == pytest.approx([85.0, 15.0, 15.0], abs=0.2)
    assert rec["problem"]["places_mm"] == [[65.0, 0.0, 40.0]]


def test_the_outside_given_as_a_solid_is_no_space_of_the_part():
    ball = _cyl(0.01, 0.02)
    turned = FS._explore(ball.Reversed(), "solid")[0]
    metal = FS._Within([], 0.0)
    for solid, fluid in ((FS._explore(ball, "solid")[0], True), (turned, False)):
        inside = FS._Within([solid], 1e-9)
        assert FS.holds_fluid(inside, 0, metal, 0.03) is fluid and inside.outside == (set() if fluid else {0})


def test_a_lid_in_the_outside_air_is_told_as_open_to_the_outside(monkeypatch):
    # the cut found the outside on both sides of the lid; the flood, which says where it gets out, found no place
    ports = [_port("near", "outlet", (0.1, 0, 0), (1, 0, 0)), _port("far", "outlet", (0.2, 0, 0), (1, 0, 0))]
    monkeypatch.setattr(FS, "_Skin", lambda *_a: None)
    monkeypatch.setattr(FS, "_gets_out", lambda *_a: {})
    behind, told = FS._behind([], [], ports, 0.1, None, {}, lambda *_a: None, {"near"})
    assert behind == [{"openings": ["near"], "outside": True}, {"openings": ["far"]}]
    assert "the space behind near is open to the outside" in told and "no closed space was found behind far" in told


def test_the_kernels_own_report_gives_the_places():
    class Alert:
        def __init__(self, shape):
            self.shape = shape

        def GetShape(self):
            return self.shape

    class Report:
        def GetAlerts(self, gravity):
            return [Alert(_cyl(0.001, 0.002, p=(0.01, 0, 0))), Alert(_cyl(0.001, 0.002, p=(0.01, 0, 0))),
                    Alert(_cyl(R_OUT, L)), object()] if gravity.name.endswith("Warning") else []
    # (each place once; a shape as large as a body says no place)
    assert FS._kernel_places(Report(), [_cyl(R_OUT, L)]) == [[10.0, 0.0, 1.0]]


@pytest.mark.parametrize("disc_too", [False, True])
def test_one_lid_the_kernel_fails_on_gives_way_alone_or_is_named(tmp_path, monkeypatch, disc_too):
    # the kernel fails its whole cut on one lid and does not say which (one of 413 on a real part): the lid is found by
    # cutting with fewer of them, and gives way to the disc inside its mouth - or its opening is named
    import OCP.BOPAlgo as BOP
    from OCP.BOPAlgo import BOPAlgo_MakerVolume
    bad: list = []
    real_loop, real_disc = FS._rim_loop, FS._disc

    def rim_loop(edges, port, *a):
        got = real_loop(edges, port, *a)
        if port["name"] == "outlet":
            bad.append(got[0])
        return got

    def disc(port):
        got = real_disc(port)
        if disc_too and port["name"] == "outlet":
            bad.append(got)
        return got

    class Kernel(BOPAlgo_MakerVolume):
        def AddArgument(self, shape):
            self.has = getattr(self, "has", False) or any(shape.IsSame(b) for b in bad)
            super().AddArgument(shape)

        def HasErrors(self):
            return self.has or super().HasErrors()
    monkeypatch.setattr(FS, "_rim_loop", rim_loop)
    monkeypatch.setattr(FS, "_disc", disc)
    monkeypatch.setattr(BOP, "BOPAlgo_MakerVolume", Kernel)
    part = _together(_tube(), _tube(0.05, p=(0.2, 0, 0)))
    ports = [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1)),
             _port("in_2", "inlet", (0.2, 0, 0), (0, 0, -1)), _port("out_2", "outlet", (0.2, 0, 0.05), (0, 0, 1))]
    rec = FS.build(_job(_write(part, tmp_path), ports), tmp_path)
    assert bad and rec["lids_kernel_failed"] == (2 if disc_too else 1), rec
    if disc_too:
        assert rec["code"] == "port_off_fluid" and "the CAD kernel fails on every lid tried for outlet" in rec["words"]
        assert rec["problem"]["behind"][0] == {"openings": ["outlet"], "lid_fails": True}
    else:
        assert rec["ok"] and rec["caps_disc"] == 1 and rec["caps_loop"] == 3 and len(rec["spaces"]) == 2, rec


def _block_with_bore(flawed=False):
    """A block with a straight bore along z. `flawed`: one edge of the bore's outline runs the wrong way round, so the
    kernel's check refuses that face and every solid it bounds."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    block = _cut(BRepPrimAPI_MakeBox(gp_Pnt(-0.02, -0.02, 0), gp_Pnt(0.02, 0.02, L)).Shape(), _cyl(R_IN, L))
    if not flawed:
        return block
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools_ReShape
    from OCP.TopoDS import TopoDS, TopoDS_Iterator, TopoDS_Wire
    bore = next(f for f in FS._explore(block, "face") if abs(FS._area(f) - 2 * math.pi * R_IN * L) < 1e-9)
    b, outline, face = BRep_Builder(), TopoDS_Wire(), TopoDS.Face_s(bore.EmptyCopied())
    b.MakeWire(outline)
    edges = TopoDS_Iterator(FS._explore(bore, "wire")[0])
    for k in range(4):
        b.Add(outline, edges.Value().Reversed() if k == 1 else edges.Value())
        edges.Next()
    b.Add(face, outline)
    swap = BRepTools_ReShape()
    swap.Replace(bore, face)
    return swap.Apply(block)


def _ends():
    return [_port("inlet", "inlet", (0, 0, 0), (0, 0, -1)), _port("outlet", "outlet", (0, 0, L), (0, 0, 1))]


def test_lids_on_the_parts_own_edges_close_the_fluid_without_cutting_and_give_the_same_fluid(tmp_path, monkeypatch):
    cad = _write(_block_with_bore(), tmp_path)
    rec = FS.build(_job(cad, _ends(), interior=(0, 0, L / 2)), tmp_path)
    assert rec["ok"], rec
    assert rec["closed_on_own_edges"]
    monkeypatch.setattr(FS, "lids_on_own_edges", lambda *_a: False)
    cut = FS.build(_job(cad, _ends(), interior=(0, 0, L / 2)), tmp_path)
    assert cut["ok"] and not cut["closed_on_own_edges"]
    assert rec["volume_m3"] == pytest.approx(cut["volume_m3"], rel=1e-9)
    assert rec["fluid_faces"] == cut["fluid_faces"]


def test_two_bodies_are_still_cut_against_each_other(tmp_path):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    both = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(both)
    b.Add(both, _tube(L / 2))
    b.Add(both, _tube(L / 2, p=(0, 0, L / 2)))
    rec = FS.build(_job(_write(both, tmp_path), _ends(), interior=(0, 0, L / 2)), tmp_path)
    assert rec["ok"], rec
    assert not rec["closed_on_own_edges"]


def test_a_part_whose_own_face_is_flawed_is_named_with_the_place_and_never_cut(tmp_path, monkeypatch):
    cad = _write(_block_with_bore(flawed=True), tmp_path)
    cuts = []
    from OCP import BOPAlgo
    real = BOPAlgo.BOPAlgo_MakerVolume

    class Watched(real):
        def SetIntersect(self, on):
            cuts.append(on)
            super().SetIntersect(on)

    monkeypatch.setattr(BOPAlgo, "BOPAlgo_MakerVolume", Watched)
    rec = FS.build(_job(cad, _ends(), interior=(0, 0, L / 2)), tmp_path)
    assert not rec["ok"] and rec["code"] == "part_flawed", rec
    assert "1 face(s) of your part" in rec["words"]
    assert rec["problem"]["at_mm"][0] == pytest.approx([0.0, 0.0, 50.0], abs=0.2)
    assert rec["problem"]["users_to_settle"] is False
    assert cuts == [False]
