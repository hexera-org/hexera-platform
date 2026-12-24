# Responsibility: Verify that two walls of a mid-surface that do not meet are named with their gap, and joined by the
# surfaces Opus's script draws between them (cad/shell_connect): only what closes a gap, in the metal, on no wall, is taken,
# the record says it, and nothing changes when it cannot be.
# Boundaries: a stepped tube (two rings on different radii) and two plates, written as cad/midsurface writes them.
from __future__ import annotations

import json

import pytest

pytest.importorskip("OCP.BRepFill")

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: E402
from OCP.Geom import Geom_CylindricalSurface  # noqa: E402
from OCP.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt  # noqa: E402

from meshpipeline.cad import midsurface as ms  # noqa: E402
from meshpipeline.cad import shell_connect as C  # noqa: E402


def ring(r, z0, z1):
    s = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), r)
    return BRepBuilderAPI_MakeFace(s, 0.0, 6.283185307179586, z0, z1, 1e-7).Face()


def plate(at, normal, a, b):
    return BRepBuilderAPI_MakeFace(gp_Pln(gp_Ax3(gp_Pnt(*at), gp_Dir(*normal))), -a, a, -b, b).Face()


def written(folder, faces, open_at, body=None):
    folder.mkdir()
    names = [f"Mid_{i + 1}" for i in range(len(faces))]
    body = body or ["Part_1"] * len(faces)
    rec = {"mids": [{"id": n, "body": b, "thickness_mm": 2.0, "area_mm2": ms._area(f), "extended": []}
                    for n, f, b in zip(names, faces, body, strict=True)],
           "surface_faces": names, "notes": [], "checks": {"no_open_edge": False},
           "sewn": [{"body": b, "faces": body.count(b), "open_edges": len(open_at.get(b, [])),
                     "open_at_mm": open_at.get(b, [])} for b in dict.fromkeys(body)]}
    ms._write(rec, ms._compound(faces), folder)
    return folder


def stepped(tmp_path):
    # (a thicker tube's middle runs 1 mm outside the thinner one's: their ends face each other at z = 10)
    return written(tmp_path / "s", [ring(20.0, 0.0, 10.0), ring(21.0, 10.0, 20.0)],
                   {"Part_1": [[-20.0, 0.0, 10.0], [-21.0, 0.0, 10.0]]})


def test_the_open_edges_are_named_with_the_wall_beside_them(tmp_path):
    a, b = C.gaps(stepped(tmp_path))
    assert (a["wall"], a["near"][0]["wall"]) == ("Mid_1", "Mid_2") and (b["wall"], b["near"][0]["wall"]) == ("Mid_2", "Mid_1")
    assert a["near"][0]["gap_mm"] == pytest.approx([1.0, 1.0], abs=1e-3)
    assert a["length_mm"] == pytest.approx(125.66, abs=0.01)


def test_a_wall_that_stops_short_is_named_and_carried_to_the_face_beside_it(tmp_path):
    d = written(tmp_path / "t", [plate((0, 0, 0), (0, 0, 1), 20, 20), plate((0, 0, 6), (1, 0, 0), 5, 10)],
                {"Part_1": [[0.0, 0.0, 1.0]]})
    edge = C.gaps(d)[0]
    assert edge["wall"] == "Mid_2" and edge["near"][0]["gap_mm"] == pytest.approx([1.0, 1.0], abs=1e-6)
    got = C.add(d, [plate((0, 0, 0.5), (1, 0, 0), 0.5, 10)])
    assert (got["joined"], got["open_edges"], got["why"]) == (1, 0, "") and got["added"][0]["to"] == "Mid_1"


def flat_ring(r0, r1, z):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.gp import gp_Ax2, gp_Circ

    def wire(r):
        return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(
            gp_Circ(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), r)).Edge()).Wire()

    from OCP.TopoDS import TopoDS
    face = BRepBuilderAPI_MakeFace(wire(r1), True)
    face.Add(TopoDS.Wire_s(wire(r0).Reversed()))
    return face.Face()


def tube(r0, r1, z0, z1):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2
    from OCP.TopAbs import TopAbs_SOLID

    at = gp_Ax2(gp_Pnt(0, 0, z0), gp_Dir(0, 0, 1))
    cut = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(at, r1, z1 - z0).Shape(), BRepPrimAPI_MakeCylinder(at, r0, z1 - z0).Shape())
    m = ms._map(cut.Shape(), TopAbs_SOLID)
    return [m.FindKey(i) for i in range(1, m.Extent() + 1)]


def test_the_surface_drawn_between_two_walls_is_sewn_in_and_told(tmp_path):
    d = stepped(tmp_path)
    assert C.names(d)["walls"] == ["Mid_1", "Mid_2"] and {w: len(p) for w, p in C.names(d)["open"].items()} == {"Mid_1": 1, "Mid_2": 1}
    got = C.add(d, [flat_ring(20.0, 21.0, 10.0)], metal=tube(19.0, 22.0, 0.0, 20.0))
    assert (got["joined"], got["open_edges"], got["why"]) == (2, 0, "")
    row = got["added"][0]
    assert {row["wall"], row["to"]} == {"Mid_1", "Mid_2"} and row["in_metal"] == 1.0
    assert row["area_mm2"] == pytest.approx(3.14159265 * (21 ** 2 - 20 ** 2), rel=1e-4)
    rec = json.loads((d / ms.RECORD_FILE).read_text())
    assert rec["checks"]["no_open_edge"] and "surface(s) Opus drew" in rec["notes"][-1] and C.gaps(d) == []
    assert [x for m in rec["mids"] for x in m["extended"]][0]["by"] == "script"
    # (only the two far ends are open now)
    s = C._Surface(d)
    assert len(s.faces) == len(rec["surface_faces"]) and len(C._open_edges(s.faces, None, 1e-3)) == 2


def test_what_is_drawn_beside_the_point_is_said_and_nothing_is_written(tmp_path):
    d = stepped(tmp_path)
    before = (d / ms.SURFACE_FILE).read_bytes()
    metal = tube(19.0, 22.0, 0.0, 20.0)
    assert "outside the metal" in C.add(d, [flat_ring(2.0, 15.0, 10.0)], metal=metal)["why"]
    assert "lies on a wall" in C.add(d, [ring(20.0, 2.0, 5.0)], metal=metal)["why"]
    assert "closes no open edge" in C.add(d, [flat_ring(20.2, 20.8, 10.0)], metal=metal)["why"]
    assert (d / ms.SURFACE_FILE).read_bytes() == before


def test_a_drawing_that_takes_the_walls_with_it_leaves_them_as_they_were(tmp_path):
    # (a script that joins its surface to the walls hands back their pieces too)
    d = stepped(tmp_path)
    got = C.add(d, [flat_ring(20.0, 21.0, 10.0), ring(20.0, 0.0, 10.0), ring(21.0, 10.0, 20.0)])
    assert got["joined"] == 2 and len(got["added"]) == 1 and "2 of the surfaces drawn lie on a wall" in got["why"]
    assert len(C._Surface(d).faces) == 3


def test_a_strip_drawn_from_both_sides_of_a_gap_is_in_the_record_once(tmp_path):
    d = stepped(tmp_path)
    got = C.add(d, [flat_ring(20.0, 21.0, 10.0), flat_ring(20.0, 21.0, 10.0)], metal=tube(19.0, 22.0, 0.0, 20.0))
    assert (got["joined"], got["open_edges"], got["why"]) == (2, 0, "")
    assert len(got["added"]) == 1 and "1 surface(s) Opus drew" in json.loads((d / ms.RECORD_FILE).read_text())["notes"][-1]
    s, rec = C._Surface(d), json.loads((d / ms.RECORD_FILE).read_text())       # (_Surface: refuses a record of other faces)
    assert len(s.faces) == len(rec["surface_faces"]) == 3 and rec["sewn"][0]["faces"] == 3


def test_a_surface_that_leaves_the_metal_is_refused_with_how_far_and_where(tmp_path):
    d = stepped(tmp_path)
    before = (d / ms.SURFACE_FILE).read_bytes()
    # (a 2 mm wall: more than half of it in the metal, and up to 0.4 mm outside)
    why = C.add(d, [flat_ring(20.0, 21.0, 10.0)], metal=tube(19.0, 20.6, 0.0, 20.0))["why"]
    assert "outside the metal" in why and "mm out" in why and "2 mm thick" in why, why
    assert (d / ms.SURFACE_FILE).read_bytes() == before
    assert C.add(d, [flat_ring(20.0, 21.0, 10.0)], metal=tube(19.0, 20.95, 0.0, 20.0))["joined"] == 2
