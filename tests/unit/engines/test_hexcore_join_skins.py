# Responsibility: Pin WALL-tmp40: when the hex core's join of a file's solids loses the part because one solid carries a zero-thickness skin (the CAD kernel then reads its neighbour as inside it), the skins are left out before the one join, and said in one line; a part without skins is joined as it was read, and one the join cannot keep, or whose pieces touch along a line, stops there with the places.
# Boundaries: solids built here with OpenCASCADE (the plate with a skin from tests/unit/cad/test_zero_skins); gmsh joins them. Nothing is read from disk but the test's own files.
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer.routes import hexcore as HC  # noqa: E402
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM  # noqa: E402

# THE DEFECT (ASM9, a 9-solid bolted tube, 21 Dec): two skins on the tube; every join "kept" one body 1.58 mm short of
# the part's box (76,550 of 90,384 mm3: the tube swallowed a boss and a bolt), and the part went to the wrap.


def _plate_with_a_skin():
    spec = importlib.util.spec_from_file_location(
        "zero_skins_fixture", Path(__file__).resolve().parents[1] / "cad" / "test_zero_skins.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._plate_with_a_skin()


def _model(tmp_path: Path, peg_radius: float, peg_z0: float, peg_h: float) -> None:
    """The 40 x 40 x 10 plate (a 10 mm hole, its floor a skin lying on the uncut bottom face) and a peg on the hole's
    axis, read into a fresh gmsh model named as the wall stage names it."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.TopoDS import TopoDS_Compound

    peg = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20, 20, peg_z0), gp_Dir(0, 0, 1)), peg_radius, peg_h).Shape()
    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    b.Add(comp, _plate_with_a_skin())
    b.Add(comp, peg)
    path = tmp_path / "part.brep"
    BRepTools.Write_s(comp, str(path))
    gmsh.model.add("surf")
    gmsh.model.occ.importShapes(str(path))
    gmsh.model.occ.synchronize()


@pytest.fixture
def g():
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


PLATE = 40.0 * 40.0 * 10.0 - 3.141592653589793 * 25.0 * 10.0


def test_a_skin_that_misleads_the_join_is_left_out_and_the_part_kept(g, tmp_path):
    """A peg filling the hole from below, its top on the skin: joined as read the part is lost (the kernel reads the peg
    as inside the plate); with the skin left out first the join keeps both, their volumes summed, and says so."""
    _model(tmp_path, 5.0, -5.0, 5.0)
    rec: dict = {}
    assert BM.join_solids(g, rec)
    j = rec["join"]
    assert j["kept"] and "why" not in j
    assert j["joined"]["volume_mm3"] == pytest.approx(PLATE + 3.141592653589793 * 25.0 * 5.0, rel=1e-4)
    assert j["skins"] == {"rule": BM.RULE_JOIN_SKINS, "faces": 1, "solids": 1, "kept": True}
    assert j["words"].startswith("1 zero-thickness skin (a face lying on another face of the same solid")
    vols = [t for _d, t in g.model.getEntities(3)]
    lo = min(g.model.getBoundingBox(3, v)[2] for v in vols)
    assert lo == pytest.approx(-5.0, abs=1e-6)                  # the peg is in the joined part


def test_a_part_with_a_skin_that_misleads_nothing_keeps_its_parts(g, tmp_path):
    """A peg clear of the hole's wall: joined with the skin left out, both pieces kept."""
    _model(tmp_path, 4.0, -6.0, 8.0)
    rec: dict = {}
    assert BM.join_solids(g, rec)
    j = rec["join"]
    assert j["kept"] and j["joined"]["solids"] and (j["skins"]["faces"], j["skins"]["kept"]) == (1, True)


def test_a_part_without_skins_is_joined_as_it_was_read_and_says_nothing(g):
    _two_boxes_apart(g, 0.01)
    rec: dict = {}
    assert BM.join_solids(g, rec)
    assert rec["join"]["kept"] and "skins" not in rec["join"] and not rec["join"].get("words")
    assert len(g.model.getEntities(3)) == 2                     # a hair apart: apart, as drawn


def test_a_join_the_kernel_refuses_is_made_once_and_not_kept(g, monkeypatch):
    _two_boxes_apart(g, 0.01)
    calls: list = []

    def fuse(*_a, **_k):
        calls.append(1)
        raise Exception("Union failed - BOPAlgo_AlertBuilderFailed ")
    monkeypatch.setattr(g.model.occ, "fuse", fuse)
    rec: dict = {}
    assert not BM.join_solids(g, rec)
    assert len(calls) == 1 and "BOPAlgo_AlertBuilderFailed" in rec["join"]["why"]


def test_the_skin_words_only_for_a_kept_join():
    assert BM.join_skins_words({"skins": {"faces": 2, "solids": 1, "kept": True}}).startswith(
        "2 zero-thickness skins (")
    assert BM.join_skins_words({"skins": {"faces": 2, "solids": 1}}) == ""
    assert BM.join_skins_words({}) == ""


def test_the_route_tells_the_engineer_what_the_join_did(tmp_path):
    """The hex core route reads the wall stage's join words into its build choices (one line for the engineer)."""
    case = tmp_path / "case"
    case.mkdir()
    (case / "bodyfit_surface.json").write_text(
        '{"join": {"words": "1 zero-thickness skin was left out so the part\'s solids could be joined."}}')
    told = HC.build_choices(tmp_path, {})
    assert told["join"]["words"].startswith("1 zero-thickness skin")



def _two_boxes_apart(g, gap: float) -> None:
    g.model.add("surf")
    g.model.occ.addBox(0, 0, 0, 10, 10, 10)
    g.model.occ.addBox(10 + gap, 0, 0, 10, 10, 10)
    g.model.occ.synchronize()


def test_pieces_touching_along_a_line_stop_the_wall_there(tmp_path):
    """Two boxes that share one edge and nothing else: the wall stops before any meshing, with the line's place."""
    import json

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
        gmsh.model.occ.addBox(10, 10, 0, 10, 10, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(tmp_path / "part.brep"))
    finally:
        gmsh.finalize()
    rec: dict = {}
    rc = BM.surface(tmp_path, {"wall_m": 0.002, "min_m": 0.0005, "far_m": 0.1},
                    {"file": "part.brep", "to_metres": 0.001}, rec)
    spot = json.loads(json.dumps(rec["spot"]))
    assert rc == BM.FOLDED and spot["kind"] == "touching" and spot["lines"] == 1, spot
    assert spot["places"][0]["at_mm"] == [10.0, 10.0, 5.0]


def test_the_wall_read_drops_edges_shorter_than_their_tolerance(g, tmp_path, monkeypatch):
    """WALL-tmp43 on a real solid with such an edge, through the FEA load's own preparation (nothing stands in for it):
    the edge is gone from the model, and the read records it and says it. A clean box is left as read."""
    from OCP.BRepTools import BRepTools
    from tests.unit.engineer.test_gmsh_prep_overlap import _slab_with_a_degenerate_edge

    monkeypatch.setattr(BM, "READ_PREP", {})
    g.model.add("clean")
    g.model.occ.addBox(0, 0, 0, 1, 1, 1)
    g.model.occ.synchronize()
    assert BM.prepare_read(g) is None and not BM.READ_PREP
    path = tmp_path / "slab.brep"
    BRepTools.Write_s(_slab_with_a_degenerate_edge(), str(path))
    g.model.add("slab")
    g.model.occ.importShapes(str(path))
    g.model.occ.synchronize()
    before = len(g.model.getEntities(1))
    done = BM.prepare_read(g)
    assert done and done["edges"] >= 1 and done["parts"] == 1 and done["skins"] == 0
    assert len(g.model.getEntities(1)) < before
    assert BM.READ_PREP["rule"] == BM.RULE_READ_PREP
    assert "shorter than" in BM.read_prep_words({"read_prep": BM.READ_PREP})


def test_the_route_tells_the_engineer_what_the_read_did(tmp_path):
    case = tmp_path / "case"
    case.mkdir()
    (case / "bodyfit_surface.json").write_text('{"read_prep": {"rule": "WALL-tmp43", "edges": 2, "parts": 1}}')
    told = HC.build_choices(tmp_path, {})
    assert told["read_prep"]["edges"] == 2 and told["read_prep"]["words"].startswith("2 edges shorter")
