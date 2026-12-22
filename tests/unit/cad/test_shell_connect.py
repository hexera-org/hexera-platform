# Responsibility: Verify that two walls of a mid-surface that do not meet are named with their gap, and joined where the
# engineer says so (cad/shell_connect): the strip meets both, the record says it, and nothing changes when it cannot be.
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
           "surface_faces": names, "notes": [], "checks": {"connected": False},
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


def test_two_rings_a_step_apart_are_made_one_surface(tmp_path):
    d = stepped(tmp_path)
    got = C.connect(d, [["Mid_1", "Mid_2"]])
    assert got == {"joined": 2, "open_edges": 0, "why": ""}
    rec = json.loads((d / ms.RECORD_FILE).read_text())
    assert rec["checks"]["connected"] and rec["sewn"][0]["open_edges"] == 0
    s = C._Surface(d)
    assert len(s.faces) == len(rec["surface_faces"]) and sum(map(ms._area, s.faces)) == pytest.approx(
        2 * 3.14159265 * (20 * 10 + 21 * 10 + 20.5 * 1), rel=1e-4)
    # (only the two far ends are open now)
    assert len(C._open_edges(s.faces, None, 1e-3)) == 2 and C.gaps(d) == []


def test_a_wall_that_stops_short_is_carried_to_the_face_beside_it(tmp_path):
    d = written(tmp_path / "t", [plate((0, 0, 0), (0, 0, 1), 20, 20), plate((0, 0, 6), (1, 0, 0), 5, 10)],
                {"Part_1": [[0.0, 0.0, 1.0]]})
    edge = C.gaps(d)[0]
    assert edge["wall"] == "Mid_2" and edge["near"][0]["gap_mm"] == pytest.approx([1.0, 1.0], abs=1e-6)
    assert C.connect(d, [["Mid_2", "Mid_1"]])["open_edges"] == 0


def test_what_cannot_be_joined_is_said_and_nothing_is_written(tmp_path):
    d = written(tmp_path / "u", [ring(20.0, 0.0, 10.0), ring(21.0, 10.0, 20.0)], {"Part_1": [[-20.0, 0.0, 10.0]]},
                body=["Part_1", "Part_2"])
    before = (d / ms.SURFACE_FILE).read_bytes()
    assert "separate parts" in C.connect(d, [["Mid_1", "Mid_2"]])["why"]
    assert "Mid_9" in C.connect(d, [["Mid_1", "Mid_9"]])["why"]
    assert (d / ms.SURFACE_FILE).read_bytes() == before
