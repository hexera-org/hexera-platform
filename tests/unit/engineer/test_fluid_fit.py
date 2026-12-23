# Responsibility: Verify that a mesh inside a part is held against the fluid the staging found there: its volume, its box, with the
#   side and the place, on every route that meshes one, and in the size record of the run (step 8; a pipe's water meshed 5 mm into
#   its metal was told as the right size, with no volume at all, 22 Dec).
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engineer import fluid_fit as FF
from meshpipeline.engines.bodyfit import fluid_solid as FS
from meshpipeline.engines.bodyfit import internal as I
from meshpipeline.pipeline import true_size_gate as TSG

HEAD = "FoamFile\n{\n    version 2.0;\n    format ascii;\n    class %s;\n    object %s;\n}\n"


def _mesh(case: Path, *blocks) -> None:
    """The boundary of a polyMesh that is whole blocks (lo, hi in mm), in faces of 5 mm; each block's two x ends are openings."""
    pm = case / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    P, wall, ports = [], [], []
    for lo, hi in blocks:
        for x in range(3):
            u, v = (x + 1) % 3, (x + 2) % 3
            us, vs = (np.arange(lo[k], hi[k] + 1e-9, 5.0) for k in (u, v))
            for end in (0, 1):
                for i, j in np.ndindex(len(us) - 1, len(vs) - 1):
                    corners = [(us[i], vs[j]), (us[i + 1], vs[j]), (us[i + 1], vs[j + 1]), (us[i], vs[j + 1])][:: 1 if end else -1]
                    (wall if x else ports).append([len(P) + k for k in range(4)])
                    for c in corners:
                        q = [0.0] * 3
                        q[x], q[u], q[v] = (lo, hi)[end][x], *c
                        P.append(q)
    F = wall + ports
    write = lambda name, cls, rows: (pm / name).write_text(HEAD % (cls, name) + f"{len(rows)}\n(\n" + "\n".join(rows) + "\n)\n")  # noqa: E731
    write("points", "vectorField", ["(" + " ".join(f"{v * 1e-3:.9g}" for v in p) + ")" for p in P])
    write("faces", "faceList", [f"4({' '.join(map(str, f))})" for f in F])
    write("owner", "labelList", ["0"] * len(F))
    write("boundary", "polyBoundaryMesh", [f"{n}\n{{\n type {t};\n nFaces {k};\n startFace {s};\n}}" for n, t, k, s in
                                           (("wall", "wall", len(wall), 0), ("ports", "patch", len(ports), len(wall)))])


def _staged(case: Path, *blocks) -> None:
    """What the staging keeps of a fluid that is these blocks, inside a part 5 mm thick all round."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt
    from OCP.TopoDS import TopoDS_Compound

    from meshpipeline.cad.stl_io import write_stl_binary
    whole, make, vol = TopoDS_Compound(), BRep_Builder(), []
    make.MakeCompound(whole)
    for lo, hi in blocks:
        make.Add(whole, BRepPrimAPI_MakeBox(gp_Pnt(*(v * 1e-3 for v in lo)), gp_Pnt(*(v * 1e-3 for v in hi))).Shape())
        vol.append(float(np.prod(np.subtract(hi, lo))) * 1e-9)
    BRepTools.Write_s(whole, str(case / FS.BREP_FILE))
    skin = np.array([[[-5, -5, -5], [205, 15, 15], [205, -5, 15]]]) * 1e-3
    write_stl_binary(case / I.FLUID_BOUNDARY, skin)
    I.keep_staged(case, {"wall_name": "wall", "openings": {}, "roles": {}, "wall_bounds_fluid": False},
                  {"ok": True, "volume_m3": sum(vol), **({"spaces": [{"volume_m3": v} for v in vol]} if len(vol) > 1 else {})}, {}, [])


PIPE = ([0, 0, 0], [200, 10, 10])


def test_a_mesh_that_is_its_fluid_has_both_volumes_and_nothing_off(tmp_path):
    _mesh(tmp_path, PIPE)
    _staged(tmp_path, PIPE)
    got = FF.measured(tmp_path)
    assert got["volume"]["mesh_mm3"] == pytest.approx(20000, rel=1e-4) and got["volume"]["cad_mm3"] == pytest.approx(20000)
    assert abs(got["volume"]["off_pct"]) < 0.01 and got["fluid_box"]["sides_off"] == [] and FF.misses(got) == []


def test_a_mesh_in_the_metal_says_how_much_more_it_holds_and_on_which_side(tmp_path):
    _mesh(tmp_path, ([0, 0, 0], [200, 10, 40]))
    _staged(tmp_path, PIPE)
    got = FF.measured(tmp_path)
    assert got["volume"]["off_pct"] == pytest.approx(300, abs=0.1)
    (side,) = got["fluid_box"]["sides_off"]
    assert side["side"] == "+z" and side["mesh_past_fluid_mm"] == pytest.approx(30, abs=0.01) and side["at_mm"][2] == pytest.approx(40)
    rows = FF.misses(got)
    assert "80 cm3" in rows[0]["what"] and "20 cm3" in rows[0]["what"] and "300% more" in rows[0]["what"]
    assert "reaches 30 mm past" in rows[1]["what"] and rows[1]["where"]["at_mm"] == side["at_mm"]


def test_every_separate_space_is_counted(tmp_path):
    other = ([0, 50, 0], [200, 60, 10])
    _mesh(tmp_path, PIPE)
    _staged(tmp_path, PIPE, other)
    got = FF.measured(tmp_path)
    assert got["volume"]["off_pct"] == pytest.approx(-50, abs=0.1)
    assert [s["side"] for s in got["fluid_box"]["sides_off"]] == ["+y"] and "falls 50 mm short of" in FF.misses(got)[-1]["what"]


def test_what_is_off_is_told_and_never_ends_the_mesh(tmp_path):
    from meshpipeline.engineer.ready_mesh import SAID_ONLY
    from meshpipeline.engines.cfd_engineer import final_check
    _mesh(tmp_path, ([0, 0, 0], [200, 10, 40]))
    _staged(tmp_path, PIPE)
    facts: dict = {"quality": {"mesh_ok": True}}
    FF.onto(facts, tmp_path)
    rows = final_check({}, facts)
    assert rows and all(r[SAID_ONLY] for r in rows)


def test_a_mesh_that_cannot_be_measured_says_so(tmp_path):
    facts: dict = {}
    FF.onto(facts, tmp_path)
    assert "could not be measured" in facts["volume"]["unknown"] and FF.misses(facts) == []


def test_every_route_that_meshes_inside_a_part_measures_it():
    routes = Path(FF.__file__).parent / "routes"
    inside = {f.name for f in routes.glob("*.py") if re.search(r"(\"fluid\"\] = |fluid=)staged_facts\(", f.read_text(encoding="utf-8"))}
    assert {"hexcore_internal.py", "foam_cfd.py"} <= inside
    for name in inside:
        assert re.search(r"fluid_fit\.onto\(", (routes / name).read_text(encoding="utf-8"), re.I), name


def test_the_size_inside_is_the_meshs_own_against_the_fluid_and_never_the_part_against_itself(tmp_path, monkeypatch):
    _staged(tmp_path, PIPE)
    monkeypatch.setattr("meshpipeline.application.true_size.confirmed_size_mm", lambda *_a: (210.0, 20.0, 20.0))
    part = {f"{a}{e}": v for a, lo, hi in (("x", -5, 205), ("y", -5, 15), ("z", -5, 15)) for e, v in (("min", lo / 1e3), ("max", hi / 1e3))}
    own = {f"box_{a}{e}": v / 1e3 for a, hi in (("x", 200), ("y", 10), ("z", 40)) for e, v in (("min", 0), ("max", hi))}
    v = TSG.check({"flow_topology": "internal"}, tmp_path, {"mesh_units": "m", "geometry": {"body_box": part, **own}})
    assert v.measured_mm == (200, 10, 40) and v.status == "match"
    rec = TSG.said(tmp_path)
    assert rec["fluid_mm"] == pytest.approx([200, 10, 10], rel=1e-3)
    assert "the mesh: 200 x 10 x 40 mm" in rec["words"] and "found for the fluid: 200 x 10 x 10 mm" in rec["words"]
    twice = {k: 3 * v for k, v in own.items()}
    assert TSG.check({"flow_topology": "internal"}, tmp_path, {"mesh_units": "m", "geometry": {"body_box": part, **twice}}).wrong
    assert json.loads((tmp_path / TSG.FILE).read_text())["measured_mm"] == [600, 30, 120]
