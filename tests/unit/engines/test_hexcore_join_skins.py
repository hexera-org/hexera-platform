# Responsibility: Pin WALL-tmp40: when the hex core's join of a file's solids loses the part because one solid carries a zero-thickness skin (the CAD kernel then reads its neighbour as inside it), the join is made again with the skins left out, kept by the same test and said in one line; a join that keeps the part as drawn is made exactly as before.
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
    """A peg filling the hole from below, its top on the skin: the plain join loses the part (the kernel reads the peg
    as inside the plate); with the skin left out the join keeps both, their volumes summed, and says so."""
    _model(tmp_path, 5.0, -5.0, 5.0)
    rec: dict = {}
    assert BM.join_solids(g, tmp_path, {}, rec)
    j = rec["join"]
    assert j["tries"][0]["lost"] and not j["tries"][0]["skins_left_out"]
    kept = j["tries"][j["kept"]]
    assert kept["skins_left_out"] and not kept["lost"]
    assert kept["volume_mm3"] == pytest.approx(PLATE + 3.141592653589793 * 25.0 * 5.0, rel=1e-4)
    assert j["skins"] == {"rule": BM.RULE_JOIN_SKINS, "faces": 1, "solids": 1, "kept": True}
    assert j["words"].startswith("1 zero-thickness skin (a face lying on another face of the same solid")
    vols = [t for _d, t in g.model.getEntities(3)]
    lo = min(g.model.getBoundingBox(3, v)[2] for v in vols)
    assert lo == pytest.approx(-5.0, abs=1e-6)                  # the peg is in the joined part


def test_a_join_kept_as_drawn_is_made_as_before(g, tmp_path):
    """A peg clear of the hole's wall: the plain join keeps the part - one try, no skin opened, nothing said."""
    _model(tmp_path, 4.0, -6.0, 8.0)
    rec: dict = {}
    assert BM.join_solids(g, tmp_path, {}, rec)
    j = rec["join"]
    assert len(j["tries"]) == 1 and j["kept"] == 0
    assert "skins" not in j and not j.get("words")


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


def _loosened(monkeypatch, before: float, after: float) -> None:
    """The model's loosest edge reads `before` until the hair-gap join, `after` once it is made (OCC snaps two flat
    boxes exactly; ASM9's join of round bolts in their bores left 0.031 -> 0.242 mm)."""
    reads = iter((before, after))
    monkeypatch.setattr(BM, "max_edge_tolerance", lambda _g: next(reads))


def test_a_hair_gap_join_that_leaves_edges_too_loose_for_the_wall_is_undone(g, tmp_path, monkeypatch):
    """WALL-tmp41: a hair-gap join whose edges come out 0.242 mm loose against a 0.25 mm smallest wall cell (more than
    half a cell) is undone: the boxes are meshed apart, and the record says why."""
    _two_boxes_apart(g, 0.01)
    _loosened(monkeypatch, 0.031, 0.242)
    rec: dict = {}
    assert BM.join_solids(g, tmp_path, {}, rec, close_mm=0.05, floor_mm=0.25)
    jc = rec["join"]["joined_close"]
    assert not jc["kept"] and jc["tol_rule"] == BM.RULE_JOIN_CLOSE_TOL
    assert (jc["edge_tol_before_mm"], jc["edge_tol_after_mm"], jc["curve_floor_mm"]) == (0.031, 0.242, 0.25)
    assert "more than half the wall's smallest cell" in jc["why"]
    assert len(g.model.getEntities(3)) == 2                     # apart, as drawn
    assert not rec["join"].get("words")


def test_a_hair_gap_join_the_wall_can_mesh_is_kept(g, tmp_path, monkeypatch):
    """The same join against a 1 mm smallest wall cell (0.242 mm is under half of it) is kept and said; with no wall
    cell given (the old callers) it is judged as before."""
    _two_boxes_apart(g, 0.01)
    _loosened(monkeypatch, 0.031, 0.242)
    rec: dict = {}
    assert BM.join_solids(g, tmp_path, {}, rec, close_mm=0.05, floor_mm=1.0)
    jc = rec["join"]["joined_close"]
    assert jc["kept"] and "tol_rule" not in jc
    assert len(g.model.getEntities(3)) == 1
    assert "2 pieces of the part less than 0.05 mm apart were joined" in rec["join"]["words"]


def test_cells_of_one_body_sharing_faces_are_merged(g):
    """WALL-tmp42: two boxes fragmented into conformal cells sharing a face (the join's removeAllDuplicates hands such
    cells back) are fused into one solid, its curves no longer bordered by more than two faces, and said."""
    g.model.add("surf")
    g.model.occ.addBox(0, 0, 0, 10, 10, 10)
    g.model.occ.addBox(10, 0, 0, 10, 10, 10)
    g.model.occ.fragment([(3, 1)], [(3, 2)])
    g.model.occ.addBox(30, 0, 0, 5, 5, 5)                       # apart: left as it is
    g.model.occ.synchronize()
    assert BM.brep_shared_curves(g)
    rec: dict = {"join": {"words": ""}}
    assert BM.merge_face_cells(g, rec)
    assert not BM.brep_shared_curves(g)
    assert len(g.model.getEntities(3)) == 2
    m = rec["merged_cells"]
    assert (m["cells"], m["groups"], m["solids_after"], m["kept"]) == (3, 1, 2, True)
    assert m["volume_mm3"] == pytest.approx(2000.0 + 125.0)
    assert rec["join"]["words"] == "2 pieces the join left touching face to face were merged into 1 solid."


def test_volumes_sharing_no_face_are_not_merged(g):
    g.model.add("surf")
    g.model.occ.addBox(0, 0, 0, 10, 10, 10)
    g.model.occ.addBox(20, 0, 0, 10, 10, 10)
    g.model.occ.synchronize()
    rec: dict = {}
    assert not BM.merge_face_cells(g, rec)
    assert "merged_cells" not in rec and len(g.model.getEntities(3)) == 2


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
