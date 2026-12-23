# Responsibility: Verify that a face or edge of a flow wall sized by name is built at that size, finer or coarser than the hex core's own rules, on the outside of a body and inside a part: round a hole, on a flat face, at its sharp and thin edges, across a narrow passage; what grows into it from beside is named; and no other face moves.
# Boundaries: gmsh in process for the wall stages of small parts; no far field and no fill but one small pipe's.
from __future__ import annotations

import json
import math

import numpy as np
import pytest
from tests.unit.engines.test_bodyfit_size_rules import _plate

from meshpipeline.engines.bodyfit import edge_sizing as ES
from meshpipeline.engines.bodyfit import mark_sizing as MKS

R = 3.0           # (the hole of the 60 x 40 x 12 mm block, at 30, 20; a 2 mm thick tab on its end at x = 60 to 80)


def _hole():
    a, z = np.meshgrid(np.linspace(0, 2 * math.pi, 80, endpoint=False), np.linspace(0, 12, 30))
    return np.stack([30 + R * np.cos(a), 20 + R * np.sin(a), z], -1).reshape(-1, 3)


def _flat(x0, x1, y0, y1, z):
    x, y = np.meshgrid(np.linspace(x0, x1, 60), np.linspace(y0, y1, 60))
    P = np.stack([x, y, 0 * x + z], -1).reshape(-1, 3)
    return P[np.hypot(P[:, 0] - 30, P[:, 1] - 20) > R]


def _mark(i, mm, pts, line=None):
    return {"id": i, "what": "size", "mm": float(mm), "pts_m": (np.asarray(pts, float) / 1e3).round(9).tolist(),
            **({"edge": "E1", "line_m": (np.asarray(line, float) / 1e3).round(9).tolist()} if line is not None else {})}


def _wall(ws, *marks, **spec):
    rec = _plate(ws, **({"marks": list(marks)} if marks else {}), **{"edge_scale": ES.AS_THE_WALL, **spec})
    return rec, {m["id"]: m for m in rec.get("marks") or []}


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    return _wall(tmp_path_factory.mktemp("plain"))[0]


@pytest.mark.parametrize("asked", [0.5, 2.5, 3.75])
def test_a_hole_is_the_size_asked_finer_or_coarser_than_our_cells_round_it(tmp_path, plain, asked):
    """Live, 22 Dec: four holes set to 3.75 mm on the card were built at our own rule's size."""
    rec, got = _wall(tmp_path, _mark("C1", asked, _hole()))
    assert got["C1"]["before_mm"] == pytest.approx(2 * math.pi * R / 24, rel=0.1)
    # (the straight side of a cell on so round a hole is a little shorter than its share of the turn)
    assert got["C1"]["built_mm"] == pytest.approx(asked, rel=0.2)
    hole = str(got["C1"]["surfaces"][0])
    # every face the hole does not touch is as it was
    far = [f for f, (_n, mm) in plain["by_face"].items() if f != hole and mm == pytest.approx(rec["by_face"][f][1], rel=0.05)]
    assert len(far) >= len(plain["by_face"]) - 3 and rec["closed"]


def test_a_size_the_hole_is_too_small_for_takes_the_fewest_whole_cells_and_says_so(tmp_path):
    from meshpipeline.engineer.routes import built_sizes as BS
    _rec, got = _wall(tmp_path, _mark("C1", 6.0, _hole()))
    sides = math.ceil(2 * math.pi * R / 6.0)                    # (gmsh's own 12 points round every circle gave way)
    assert got["C1"]["built_mm"] == pytest.approx(2 * R * math.sin(math.pi / sides), rel=0.1)
    assert [b["what"] for b in got["C1"]["finer_by"]] == ["whole_cells"]
    said = BS.size_words(got["C1"])
    assert "whole cells" in said and "no rule was found" not in said


def test_a_flat_face_leaves_the_edge_rule_and_a_neighbours_own_cells_grow_into_it_and_are_named(tmp_path):
    from meshpipeline.engineer.routes import built_sizes as BS
    top = _mark("C1", 3.0, _flat(0, 60, 0, 40, 12))
    rec, got = _wall(tmp_path, top, edge_scale=1.0)             # (no wall size set: the edges are a quarter of the wall cell)
    assert got["C1"]["before_mm"] < 1.5 and got["C1"]["built_mm"] == pytest.approx(3.0, rel=0.15)
    assert rec["edges_handed_to_marks"]                          # its own edges take its size, the block's others keep the rule
    assert {b["what"]: b for b in rec["sizes"]["by"]}["sharp_edges"]["area_pct"] > 5.0
    by = {b["what"] for b in got["C1"]["finer_by"]}
    assert "curvature" in by and by <= {"curvature", "sharp_edges", "thin_edges", "whole_cells"}      # the hole nobody sized
    said = BS.size_words({**got["C1"], "built_mm": 1.0})
    assert "the cells round the curves beside it" in said and "a size on the faces beside it" in said


def test_two_named_faces_side_by_side_the_finer_grows_into_the_coarser_by_its_name(tmp_path):
    _rec, got = _wall(tmp_path, _mark("C1", 5.0, _flat(0, 60, 0, 40, 12)), _mark("C2", 0.8, _hole()))
    assert got["C2"]["built_mm"] == pytest.approx(0.8, rel=0.1)
    assert got["C1"]["finer_by"][0]["what"] == "asked:C2"


def test_a_thin_face_nobody_sized_keeps_its_two_cells_across_and_a_named_one_does_not(tmp_path):
    under = _mark("C1", 3.0, np.vstack([_flat(0, 60, 0, 40, 0), _flat(60, 80, 10, 30, 0)]))
    rec, got = _wall(tmp_path / "a", under)
    assert got["C1"]["finer_by"] == [] or got["C1"]["finer_by"][0]["what"] in ("thin_edges", "curvature")
    assert {b["what"] for b in rec["sizes"]["by"]} >= {"thin_edges"}
    # the tab's 2 mm end face, named: only the thin sides next to it that nobody sized still grow into it; those named too, none
    u, z = np.meshgrid(np.linspace(0, 20, 60), np.linspace(0, 2, 12))
    end, *sides = (np.stack(v, -1).reshape(-1, 3) for v in ((0 * u + 80, 10 + u, z), (60 + u, 0 * u + 10, z), (60 + u, 0 * u + 30, z)))
    _rec, one = _wall(tmp_path / "b", _mark("C2", 2.5, end))
    assert one["C2"]["before_mm"] < 1.3 and one["C2"]["finer_by"][0]["what"] == "thin_edges"
    rec, all_ = _wall(tmp_path / "b", _mark("C2", 2.5, np.vstack([end, *sides])))
    # (one 2 mm cell is all its 2 mm holds, and the row says so)
    assert all_["C2"]["built_mm"] > 1.9 * one["C2"]["before_mm"] and all_["C2"]["finer_by"][0]["what"] == "whole_cells"
    assert rec["edges"]["sized_curves"] < _rec["edges"]["sized_curves"]


def test_a_named_edge_is_its_size_along_itself_and_the_curves_beside_it_are_not(tmp_path):
    a = np.linspace(0, 2 * math.pi, 61)
    rim = np.stack([30 + R * np.cos(a), 20 + R * np.sin(a), 0 * a + 12], -1)
    _rec, got = _wall(tmp_path, _mark("C1", 3.0, _hole(), line=rim))
    assert got["C1"]["built_mm"] == pytest.approx(3.0, rel=0.2) and got["C1"]["before_mm"] < 0.9


def test_a_coarser_face_leaves_the_rest_of_the_wall_at_its_own_size(tmp_path, plain):
    """22 Dec, a plate asked at 2 mm with one hole at 5: gmsh's largest cell was raised for the hole, and all of it came out at 2.7."""
    wall = plain["sizes"]["built_mm"]
    rec, got = _wall(tmp_path, _mark("C1", 2.5 * wall, _hole()))
    assert got["C1"]["built_mm"] > 1.3 * wall                 # (a 6 mm hole takes no fewer than 4 cells round it)
    # the two faces the hole opens in grow back from it; no other face knows of it
    moved = [f for f, (_n, mm) in plain["by_face"].items() if mm != pytest.approx(rec["by_face"][f][1], rel=0.05)]
    assert len(moved) <= 3 and str(got["C1"]["surfaces"][0]) in moved, moved
    assert max(mm for _n, mm in rec["by_face"].values()) == pytest.approx(got["C1"]["built_mm"], abs=1e-3)


def test_what_nobody_sized_comes_back_from_a_coarser_size_to_the_walls_own():
    s = MKS.Sizer([{"id": "C1", "surfaces": [4], "target_mm": 5.0, "pts_mm": np.zeros((1, 3))}], 0.3)
    s.hold(None, "C1", 5.0, surfaces=[4])
    s.most = 2.0
    assert [s(2, 9, x, 0, 0, 1e22) for x in (0, 5, 10, 90)] == pytest.approx([5.0, 3.5, 2.0, 2.0])
    assert s(2, 9, 0, 0, 0, 0.4) == 0.4 and s(2, 4, 90, 0, 0, 0.4) == 5.0


def test_a_curve_drawn_beside_an_edge_is_not_that_edge():
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.addBox(0, 0, 0, 40, 20, 5)
        occ.synchronize()
        long = [e for _d, e in gmsh.model.getEntities(1) if occ.getMass(1, e) == pytest.approx(40)]
        top = next(e for e in long if gmsh.model.getBoundingBox(1, e)[1] < 1e-3 and gmsh.model.getBoundingBox(1, e)[2] > 4.9)
        line = np.stack([np.linspace(0, 40, 9), np.zeros(9), np.full(9, 5.0)], -1)
        m = {"surfaces": [s for _d, s in gmsh.model.getEntities(2)], "line_m": True, "edge": "E1", "pts_mm": line, "target_mm": 30.0}
        assert MKS.curves_of(gmsh, m) == {top}                   # (the one 5 mm under it is far within half the size asked)
        assert MKS.curves_of(gmsh, {**m, "edge": None}) == set()    # (a formula's points are no edge of the part)
    finally:
        gmsh.finalize()


def test_opus_own_fix_of_a_named_face_is_the_later_word_there():
    pts = np.array([[0.0, 0, 0], [10, 0, 0]])
    s = MKS.Sizer([{"id": "C1", "surfaces": [4], "target_mm": 5.0, "pts_mm": pts}], 0.3)
    s.hold(None, "C1", 5.0, surfaces=[4])
    s.hold(None, "X1", 1.0, surfaces=[4], again=True)
    assert s(2, 4, 5, 0, 0, 0.2) == 1.0
    s.hold(None, "X2", 8.0, surfaces=[4], again=True)
    assert s.held[(2, 4)] == (8.0, "asked:X2")


# ------------------------------------------------------------------------------------------------ inside a part
def _stepped(ws):
    """A 20 mm pipe stepping down to 8 mm, its fluid staged, and a size file at our own cells across each passage."""
    pytest.importorskip("OCP")
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    from meshpipeline.engines.bodyfit import fluid_solid as FS
    from meshpipeline.engines.bodyfit import internal_plan as IP
    wide, tight, half = 0.010, 0.004, 0.03
    cyl = lambda r, z, h: BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), r, h).Shape()  # noqa: E731
    bore = BRepAlgoAPI_Fuse(cyl(wide, 0, half), cyl(tight, half, half)).Shape()
    BRepTools.Write_s(BRepAlgoAPI_Cut(cyl(0.013, 0, 2 * half), bore).Shape(), str(ws / "part.brep"))
    t = np.linspace(0, 2 * math.pi, 48, endpoint=False)

    def port(name, role, z, nz, r):
        return {"name": name, "role": role, "centroid": [0, 0, z], "normal": [0, 0, nz], "area": math.pi * r * r,
                "rim": np.c_[r * np.cos(t), r * np.sin(t), np.full(48, z)].tolist()}
    rec = FS.build({"cad": str(ws / "part.brep"), "scale": 1.0, "parallel": False,
                    "ports": [port("in", "inlet", 0.0, -1, wide), port("out", "outlet", 2 * half, 1, tight)]}, ws)
    assert rec["ok"], rec
    (ws / FS.RECORD_FILE).write_text(json.dumps(rec))
    of = {r: np.array([[r * math.cos(a), r * math.sin(a), z] for z in np.linspace(*zs, 31) for a in t])
          for r, zs in ((wide, (0, half)), (tight, (half, 2 * half)))}
    IP.write_sizes(ws / IP.SIZE_FILE, np.vstack(list(of.values())), np.concatenate([np.full(len(P), 2 * r / 12) for r, P in of.items()]))
    return of[tight] * 1e3, {"flow": "internal", "wall_name": "wall", "size_file": IP.SIZE_FILE, "min_m": 0.0002, "max_m": 0.002,
                             "wall_m": 2 * wide / 12, "layers": 3, "first_m": 0.0001, "layer_growth": 1.2, "interior_point": [0, 0, half / 2]}


def test_a_named_face_inside_a_part_is_its_size_across_a_narrow_passage(tmp_path):
    pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    pts, spec = _stepped(tmp_path)
    got, planned = {}, (tmp_path / spec["size_file"]).read_text()
    for name, marks in (("own", []), ("asked", [_mark("C1", 2.0, pts)])):
        (tmp_path / spec["size_file"]).write_text(planned)      # (a build plans its own; the wall stage writes on it)
        (tmp_path / "bodyfit_spec.json").write_text(json.dumps({**spec, **({"marks": marks} if marks else {})}))
        assert IM.main([str(tmp_path), "isurface", "2"]) == 0
        got[name] = json.loads((tmp_path / "bodyfit_isurface.json").read_text())
    m = got["asked"]["marks"][0]
    # its passage wants 0.67 mm, its curve 24 cells a turn: 1.05
    assert m["before_mm"] < 0.8 and m["built_mm"] == pytest.approx(2.0, rel=0.1), m
    assert got["asked"]["gate_named_nodes_set_aside"] > 0       # (nor does the pass for narrow passages chase it finer again)
    rest = [f for f in got["own"]["by_face"] if int(f) not in m["surfaces"]]
    was, now = ({f: got[k]["by_face"][f][1] for f in rest if f in got[k]["by_face"]} for k in ("own", "asked"))
    assert now["5"] == pytest.approx(was["5"], rel=0.1) and now["6"] == pytest.approx(was["6"], rel=0.1)      # (the wide bore)
    assert IM.main([str(tmp_path), "iP", "2"]) == 0             # and the fluid fills from that wall


def test_the_planner_gives_the_fluids_law_a_named_faces_size_and_no_other_face_its_floor(tmp_path):
    """Inside, one face sized 3.75 mm used to become the smallest cell of the whole wall (the user's own floor)."""
    from meshpipeline.engineer.routes import hexcore_internal as HI
    np.savez(tmp_path / "s.npz", X=np.array([[0.0, 0, 0], [10, 0, 0], [0, 10, 0], [10, 10, 0]]), T=np.array([[0, 1, 2], [1, 3, 2]]),
             F=np.array([7, 7]))
    applied: list = []
    scene = {"faces": [{"id": "F7", "kind": "Cylinder", "radius_mm": 4.0, "parts": ["P1"]}, {"id": "F8", "kind": "Plane", "parts": ["P1"]}],
             "parts": [{"id": "P1"}]}
    cmd = HI.commands([{"id": "C1", "op": "size", "where": ["F7"], "size_mm": 3.75}], scene, tmp_path / "s.npz", applied)
    assert "min_m" not in cmd and cmd["_face_sizes"] == [{"id": "C1", "faces": ["F7"], "mm": 3.75}]
    spot = cmd["spots"][0]
    assert spot["m"] == pytest.approx(3.75e-3) and spot["on_wall"] and spot["hold_m"] > 0 and len(spot["points"]) > 50        # (all over the face)
    assert "about 7 cells round a full circle, not" in applied[0]["note"], applied


def test_the_row_says_once_what_a_coarser_size_leaves_round_a_hole():
    from meshpipeline.engineer.routes import built_sizes as BS
    scene = {"faces": [{"id": f"F{i}", "kind": "Cylinder", "radius_mm": 4.0} for i in (6, 7)] + [{"id": "F1", "kind": "Plane", "radius_mm": None}]}
    said = BS.over_the_rule(["F6", "F7", "F1"], scene, 3.75, 24)
    assert said == "; F6, F7 as asked, over the hex core's own 1.05 mm: about 7 cells round a full circle, not 24"
    assert BS.over_the_rule(["F6"], scene, 0.5, 24) == "" == BS.over_the_rule(["F6"], scene, 3.75, 0)
