# Responsibility: BOLTS THROUGH A TUBE ARE A NORMAL ASSEMBLY (ASM9, 21 Dec): overlapping and touching bodies are
#   fragmented into one conformal model and mesh; a fragment OpenCascade gets wrong (a body's pieces do not add up to the
#   body) is undone, and every body it gets wrong is told in one stop that Opus answers (left out of the join, another
#   tolerance, each part on its own); edges shorter than their own tolerance are dropped before meshing.
# Boundaries: a synthetic bolt / nut / washer / plate / tube assembly made here with gmsh's OpenCascade kernel (no
#   customer part); gmsh in-process.
# Collaborates with: meshpipeline.engineer.gmsh_prep, meshpipeline.engineer.gmsh_facts.load.
from __future__ import annotations

from pathlib import Path

import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402

#: the tube runs along y; the bolt runs down z through both walls at y = 0
TUBE_R, TUBE_IN, TUBE_L = 16.0, 14.6, 120.0
HOLE_R, BOLT_R = 4.0, 4.2          # the shank is 0.2 mm bigger than the hole: it interpenetrates both walls


@pytest.fixture
def g():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _assembly(path: Path) -> dict[str, float]:
    """A bolt (head + shank) through a drilled tube, a plate under the head sunk 0.3 mm into the tube, a washer under
    the head sunk into the plate, a nut under the tube biting the shank: every joint an overlap. Writes a STEP; returns
    each body's volume by name."""
    occ = gmsh.model.occ
    gmsh.model.add("assembly")
    outer = occ.addCylinder(0, -TUBE_L / 2, 0, 0, TUBE_L, 0, TUBE_R)
    inner = occ.addCylinder(0, -TUBE_L / 2 - 1, 0, 0, TUBE_L + 2, 0, TUBE_IN)
    hole = occ.addCylinder(0, 0, -30, 0, 0, 60, HOLE_R)
    (tube, *_), _m = occ.cut([(3, outer)], [(3, inner), (3, hole)])
    top = TUBE_R - 0.3
    plate = occ.addBox(-15, -15, top, 30, 30, 4)
    plate_hole = occ.addCylinder(0, 0, top - 1, 0, 0, 6, BOLT_R)
    (plate, *_), _m = occ.cut([(3, plate)], [(3, plate_hole)])
    w0 = top + 4 - 0.2
    washer = occ.addCylinder(0, 0, w0, 0, 0, 1.5, 9.0)
    washer_hole = occ.addCylinder(0, 0, w0 - 1, 0, 0, 4, BOLT_R)
    (washer, *_), _m = occ.cut([(3, washer)], [(3, washer_hole)])
    h0 = w0 + 1.5 - 0.1
    shank = occ.addCylinder(0, 0, -TUBE_R - 8, 0, 0, h0 + TUBE_R + 8, BOLT_R)
    head = occ.addCylinder(0, 0, h0, 0, 0, 5, 7.0)
    (bolt, *_), _m = occ.fuse([(3, shank)], [(3, head)])
    nut = occ.addCylinder(0, 0, -TUBE_R - 6, 0, 0, 6.2, 7.0)
    nut_hole = occ.addCylinder(0, 0, -TUBE_R - 7, 0, 0, 9, BOLT_R - 0.3)   # bites the shank by 0.3 mm
    (nut, *_), _m = occ.cut([(3, nut)], [(3, nut_hole)])
    occ.synchronize()
    names = {"tube": tube[1], "plate": plate[1], "washer": washer[1], "bolt": bolt[1], "nut": nut[1]}
    vols = {}
    for name, tag in names.items():
        gmsh.model.setEntityName(3, tag, name)
        vols[name] = occ.getMass(3, tag)
    gmsh.write(str(path))
    gmsh.model.remove()
    return vols


def _shared_faces() -> int:
    return sum(1 for _d, s in gmsh.model.getEntities(2) if len(gmsh.model.getAdjacencies(2, s)[0]) == 2)


def _meshes(size: float = 3.0) -> dict[int, int]:
    # sized to the thin overlap walls by curvature, as the build's automatic refinement does (a flat 3 mm puts
    # triangles of a 0.2 mm sliver through each other)
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", 0.1)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)
    PREP.generate_volumes(gmsh)                # as the build meshes: parts left as drawn on their own
    return {t: sum(len(e) for e in gmsh.model.mesh.getElements(3, t)[1]) for _d, t in gmsh.model.getEntities(3)}


def test_bolt_through_tube_is_one_conformal_mesh(g, tmp_path):
    step = tmp_path / "bolted.step"
    vols = _assembly(step)
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is True and not loaded.get("apart")
    # the overlaps are shared: more volumes than bodies, faces shared by two volumes, no volume lost or gained beyond
    # the overlaps themselves
    assert loaded["volumes"] > len(vols)
    assert _shared_faces() > 0
    total = sum(gmsh.model.occ.getMass(3, t) for _d, t in gmsh.model.getEntities(3))
    assert total < sum(vols.values())
    assert total > vols["tube"] + vols["bolt"]
    counts = _meshes()
    assert all(n > 0 for n in counts.values()), counts


def _tube_misread(monkeypatch, vols):
    real = PREP._conserved

    def misread(before, pieces, gm):          # as OpenCascade did on ASM9's tube: its pieces did not add up
        return False if abs(before - vols["tube"]) < 1e-6 * vols["tube"] else real(before, pieces, gm)
    monkeypatch.setattr(PREP, "_conserved", misread)


def _stop(loaded, reading=None):
    from meshpipeline.engineer import spot as SPOT
    with pytest.raises(SPOT.Stopped) as got:
        PREP.stop_unjoined(gmsh, loaded, reading)
    return got.value


def test_a_body_the_join_gets_wrong_is_one_stop_with_every_place_and_no_answer_in_it(g, tmp_path, monkeypatch):
    step = tmp_path / "bolted.step"
    vols = _assembly(step)
    _tube_misread(monkeypatch, vols)
    loaded = GF.load(gmsh, str(step))
    (row,), (tube,) = loaded["not_joined"], loaded["apart"]
    assert row["part"] == f"P{tube}" and "mm3" in row["why"] and row["meets"]
    assert "nobody has said" in loaded["bond_words"] and "as asked" not in loaded["bond_words"]
    stop = _stop(loaded)
    assert stop.kind == "join" and stop.parts == [tube] and stop.count == 1
    assert len(stop.at) == len(stop.places) >= 3          # the bolt, the plate and the nut run into it
    assert all(p["apart_mm"] == 0.0 for p in stop.places[:3])
    assert f"P{tube}" in str(stop) and not any(w in str(stop).lower() for w in ("try ", "ask ", "should", "instead", "leave"))
    assert stop.more["joined_now"] == {"bond": True, "apart": [], "join_within_mm": 0.0, "heal": False}


def test_a_part_left_out_of_the_join_because_opus_said_so_is_no_stop(g, tmp_path, monkeypatch):
    step = tmp_path / "bolted.step"
    vols = _assembly(step)
    _tube_misread(monkeypatch, vols)
    (tube,) = GF.load(gmsh, str(step))["apart"]
    gmsh.model.remove()
    reading = {"apart": [f"P{tube}"]}
    loaded = GF.load(gmsh, str(step), 1.0, reading)
    assert loaded["bonded"] is True and loaded["apart"] == [tube] and "not_joined" not in loaded
    PREP.stop_unjoined(gmsh, loaded, reading)                              # nothing to stop for
    assert "as asked" in loaded["bond_words"]
    assert abs(gmsh.model.occ.getMass(3, tube) - vols["tube"]) < 1e-6 * vols["tube"]
    # the other bodies are still one conformal model among themselves; the tube shares no face with them
    tube_faces = {abs(s) for _d, s in gmsh.model.getBoundary([(3, tube)], oriented=False)}
    assert all(len(gmsh.model.getAdjacencies(2, s)[0]) == 1 for s in tube_faces)
    assert _shared_faces() > 0
    counts = _meshes()
    assert all(n > 0 for n in counts.values()), counts


def test_a_join_that_fails_outright_is_one_stop_for_every_part_and_never_a_mesh_of_parts_on_their_own(g, tmp_path, monkeypatch):
    step = tmp_path / "bolted.step"
    vols = _assembly(step)

    def broken(*_a, **_k):
        raise Exception("Fragments failed - BOPAlgo_AlertBuilderFailed")

    monkeypatch.setattr(gmsh.model.occ, "fragment", broken)
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is False
    assert loaded["volumes"] == len(vols) == len(loaded["apart"]) == len(loaded["not_joined"])
    got = sorted(gmsh.model.occ.getMass(3, t) for _d, t in gmsh.model.getEntities(3))
    assert got == pytest.approx(sorted(vols.values()), rel=1e-9)
    stop = _stop(loaded)
    assert stop.count == len(vols) and "BOPAlgo_AlertBuilderFailed" in str(stop)
    # every part on its own is Opus's word (bond: false), and then no stop
    gmsh.model.remove()
    PREP.stop_unjoined(gmsh, GF.load(gmsh, str(step), 1.0, {"bond": False}))


def test_parts_a_hair_apart_are_joined_when_opus_says_how_far(g, tmp_path):
    step = tmp_path / "gap.step"
    gmsh.model.add("two")
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(0, 0, 10.01, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.write(str(step))
    gmsh.model.remove()
    GF.load(gmsh, str(step))
    assert _shared_faces() == 0
    gmsh.model.remove()
    loaded = GF.load(gmsh, str(step), 1.0, {"join_within_mm": 0.05})
    assert loaded["bonded"] is True and _shared_faces() == 1
    assert gmsh.option.getNumber("Geometry.ToleranceBoolean") == 0.0       # (as it was, for whatever comes after)


def test_a_part_to_leave_out_that_the_file_does_not_have_is_refused_with_the_fact(g, tmp_path):
    step = tmp_path / "bolted.step"
    _assembly(step)
    with pytest.raises(ValueError, match="P99 is no part of the file"):
        GF.load(gmsh, str(step), 1.0, {"apart": ["P99"]})


def test_healing_that_is_undone_is_told_to_whoever_asked(g, tmp_path, monkeypatch):
    step = tmp_path / "bolted.step"
    _assembly(step)
    real = gmsh.model.occ.healShapes

    def loses_a_body(*a, **k):
        real(*a, **k)
        gmsh.model.occ.remove([gmsh.model.occ.getEntities(3)[0]], recursive=True)
    monkeypatch.setattr(gmsh.model.occ, "healShapes", loses_a_body)
    said = " ".join(GF.load(gmsh, str(step), 1.0, {"heal": True})["read_words"])
    assert "healing" in said and "undone" in said and "solid(s)" in said


def test_a_join_that_leaves_a_face_of_no_width_is_told_and_not_made(g):
    """A folding chair (22 Dec): its rod joined to two legs left each a face 2e-13 mm wide between two edges, and the
    elements on it were inside out."""
    from pathlib import Path
    chair = Path(__file__).parents[2] / "fixtures/geometry/fea_fold/fc_folding_chair.step"
    got = GF.load(g, str(chair))
    assert got["apart"] == [2] and "no width" in got["not_joined"][0]["why"], got
    assert _stop(got).parts == [2]
    assert PREP._no_width(g, [t for _d, t in g.model.getEntities(3)]) == 0


def test_one_part_is_not_bonded(g, tmp_path):
    gmsh.model.add("one")
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.write(str(tmp_path / "box.step"))
    gmsh.model.remove()
    loaded = GF.load(gmsh, str(tmp_path / "box.step"))
    assert loaded["bonded"] is False and "apart" not in loaded and "prepared" not in loaded


def _slab_with_a_degenerate_edge(tol: float = 0.05):
    """A 10 x 10 x 3 slab whose outline has an extra corner 0.004 mm from another, with vertex tolerances of 0.05 mm
    (as a CAD writer leaves at a seam): one edge shorter than its own tolerance."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    poly = BRepBuilderAPI_MakePolygon()
    for x, y in ((0, 0), (10, 0), (10, 10), (5.004, 10.002), (5.0, 10.0), (0, 10)):
        poly.Add(gp_Pnt(x, y, 0))
    poly.Close()
    solid = TopoDS.Solid_s(BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(poly.Wire()).Face(), gp_Vec(0, 0, 3)).Shape())
    b = BRep_Builder()
    ex = TopExp_Explorer(solid, TopAbs_VERTEX)
    while ex.More():
        v = TopoDS.Vertex_s(ex.Current())
        if abs(BRep_Tool.Pnt_s(v).X() - 5.0) < 0.01:
            b.UpdateVertex(v, tol)
        ex.Next()
    return solid


def test_an_edge_shorter_than_its_tolerance_is_dropped():
    solid = _slab_with_a_degenerate_edge()
    n, longest, tol = PREP._degenerate(solid)
    assert n >= 1 and longest < tol
    fixed, dropped = PREP.fix_solid(solid)
    assert dropped >= 1
    assert PREP._degenerate(fixed)[0] == 0
    assert PREP._volume(fixed) == pytest.approx(PREP._volume(solid), rel=1e-3)


def test_a_clean_solid_is_left_alone():
    solid = _slab_with_a_degenerate_edge(tol=1e-7)
    fixed, dropped = PREP.fix_solid(solid)
    assert dropped == 0 and fixed is solid


def test_an_edge_no_coordinate_of_the_model_can_tell_is_dropped():
    # (a spray can's nozzle had edges of 0.00002 mm, longer than their stated tolerance, 22 Dec; the slab's is 0.0045)
    solid = _slab_with_a_degenerate_edge(tol=1e-7)
    assert PREP.fix_solid(solid, 1e3)[1] == 0
    fixed, dropped = PREP.fix_solid(solid, 1e5)
    assert dropped >= 1 and PREP._degenerate(fixed, 1e5)[0] == 0
    assert PREP._volume(fixed) == pytest.approx(PREP._volume(solid), rel=1e-3)


def test_the_load_drops_degenerate_edges_and_keeps_names(g, tmp_path):
    from OCP.BRepTools import BRepTools

    path = tmp_path / "slab.brep"
    BRepTools.Write_s(_slab_with_a_degenerate_edge(), str(path))
    gmsh.model.add("named")
    gmsh.model.occ.importShapes(str(path))
    gmsh.model.occ.synchronize()
    gmsh.model.setEntityName(3, 1, "slab")
    gmsh.model.occ.addBox(20, 0, 0, 5, 5, 5)
    gmsh.model.occ.synchronize()
    gmsh.model.setEntityName(3, 2, "block")
    before = {gmsh.model.getEntityName(3, t): gmsh.model.occ.getMass(3, t) for _d, t in gmsh.model.getEntities(3)}
    got = PREP.prepare_solids(gmsh)
    assert got and got["edges"] >= 1 and got["parts"] == 1
    after = {gmsh.model.getEntityName(3, t): gmsh.model.occ.getMass(3, t) for _d, t in gmsh.model.getEntities(3)}
    assert set(after) == {"slab", "block"}
    assert after == pytest.approx(before, rel=1e-3)
    assert PREP.prepare_solids(gmsh) is None       # nothing left to drop: the model is untouched


def test_each_part_on_its_own_when_asked(g, tmp_path):
    step = tmp_path / "bolted.step"
    _assembly(step)
    loaded = GF.load(gmsh, str(step))
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    assert PREP.mesh_groups(gmsh) == [vols] and loaded["volumes"] == len(vols)
    PREP.mark_each(gmsh)
    assert PREP.mesh_groups(gmsh) == [[t] for t in vols]
    counts = _meshes()
    assert all(n > 0 for n in counts.values()), counts
    shared = [s for _d, s in gmsh.model.getEntities(2) if len(gmsh.model.getAdjacencies(2, s)[0]) == 2]
    assert shared        # a face two parts share is meshed once: its nodes are both parts' nodes
    tags, _c, _p = gmsh.model.mesh.getNodes(2, shared[0], includeBoundary=True)
    assert len(tags) > 0


def test_a_bolt_through_a_skinned_hole_is_bonded_and_meshes(g, tmp_path):
    """ASM9's defect, made here: the hole's floor left lying on the uncut wall (a zero-thickness skin, MESH-8), a bolt
    through the hole. The skin is left out of the mesh, the bolt and plate fragment correctly, and it meshes."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.TopoDS import TopoDS_Compound
    from tests.unit.cad.test_zero_skins import _plate_with_a_skin

    plate = _plate_with_a_skin()
    bolt = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20, 20, -6), gp_Dir(0, 0, 1)), 4.8, 22.0).Shape()
    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    b.Add(comp, plate)
    b.Add(comp, bolt)
    path = tmp_path / "skinned.brep"
    BRepTools.Write_s(comp, str(path))
    plate_v, bolt_v = PREP._volume(plate), PREP._volume(bolt)
    loaded = GF.load(gmsh, str(path))
    assert loaded["prepared"]["skins"] == 1
    assert loaded["bonded"] is True and not loaded.get("apart")
    got = sorted(gmsh.model.occ.getMass(3, t) for _d, t in gmsh.model.getEntities(3))
    assert got == pytest.approx(sorted([plate_v, bolt_v]), rel=1e-3)
    counts = _meshes(4.0)
    assert all(n > 0 for n in counts.values()), counts


def test_a_fragment_that_loses_a_face_is_undone_though_its_volumes_add_up(g, tmp_path, monkeypatch):
    """Two pipe bends and a channel's leg: the kernel's volumes added up and its check passed, the faces were lost."""
    step = tmp_path / "bolted.step"
    vols = _assembly(step)
    real, calls = PREP._solids_in_triangles, []

    def tube_loses_a_face(gm):                # (the first look is at the parts as drawn, the second at the fragment)
        rows = real(gm)
        calls.append(len(rows))
        most = max(abs(r[0]) for r in rows)
        return [(r[0], r[1], 0.3 * r[2] if len(calls) == 2 and abs(r[0]) == most else r[2], r[3]) for r in rows]

    monkeypatch.setattr(PREP, "_solids_in_triangles", tube_loses_a_face)
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is True and len(calls) == 3
    (apart,) = loaded["apart"]
    assert "no longer close" in loaded["not_joined"][0]["why"]
    assert abs(gmsh.model.occ.getMass(3, apart) - max(vols.values())) < 1e-6 * vols["tube"]
    assert all(n > 0 for n in _meshes().values())


def test_sound_parts_and_their_fragment_are_never_called_broken(g, tmp_path):
    step = tmp_path / "bolted.step"
    _assembly(step)
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is True and "apart" not in loaded and PREP._broken_pieces(gmsh) == set()
