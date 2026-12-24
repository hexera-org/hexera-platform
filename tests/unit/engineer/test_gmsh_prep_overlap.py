# Responsibility: BOLTS THROUGH A TUBE ARE A NORMAL ASSEMBLY (ASM9, 21 Dec): overlapping and touching bodies are
#   fragmented into one conformal model and mesh; a fragment OpenCascade gets wrong (a body's pieces do not add up to the
#   body) is undone, and every body it gets wrong is told in one stop that Opus answers (left out of the join, another
#   tolerance, each part on its own); edges shorter than their own tolerance are dropped before meshing.
# Boundaries: a synthetic bolt / nut / washer / plate / tube assembly made here with gmsh's OpenCascade kernel (no
#   customer part); gmsh in-process.
# Collaborates with: meshpipeline.engineer.gmsh_prep, meshpipeline.engineer.gmsh_facts.load.
from __future__ import annotations

import functools
import json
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

    def misread(before, pieces, volume):          # as OpenCascade did on ASM9's tube: its pieces did not add up
        return False if abs(before - vols["tube"]) < 1e-6 * vols["tube"] else real(before, pieces, volume)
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


def _sleeved_duct(path) -> tuple[float, float]:
    """A round duct, a flange at each end, and a sleeve over both whose hollows for the flanges are skins of its own, open to
    nothing (as CAD of an insulated duct is drawn): (the sleeve's volume, a flange's)."""
    occ = gmsh.model.occ
    gmsh.model.add("sleeved")

    def ring(z, long, inner, outer):
        return occ.cut([(3, occ.addCylinder(0, 0, z, 0, 0, long, outer))], [(3, occ.addCylinder(0, 0, z, 0, 0, long, inner))])[0]

    def skin(body):
        return occ.addSurfaceLoop([f for _d, f in gmsh.model.getBoundary([body], oriented=False)])
    ring(0, 60, 8, 10)
    flanges = [*ring(0, 4, 10, 15), *ring(56, 4, 10, 15)]
    drawn = [*ring(0, 60, 10, 22), *occ.copy(flanges)]
    occ.synchronize()
    sleeve = occ.addVolume([skin(b) for b in drawn])
    occ.remove(drawn)
    occ.synchronize()
    got = occ.getMass(3, sleeve), occ.getMass(*flanges[0])
    assert len(gmsh.model.getEntities(3)) == 4
    gmsh.write(str(path))
    gmsh.model.remove()
    return got


def test_a_sleeve_that_swallows_the_flanges_inside_it_is_told_and_never_called_joined(g, tmp_path):
    """OpenCascade's join gives the sleeve back without its hollows, and the hollows as two bodies inside out: with their signs
    they add up to the sleeve as drawn, and the flanges' room would be meshed twice."""
    step = tmp_path / "sleeved.step"
    sleeve, flange = _sleeved_duct(step)
    said = []
    real = gmsh.model.occ.fragment

    def watched(*a, **k):
        out = real(*a, **k)
        said.append(sorted(gmsh.model.occ.getMass(d, t) for d, t in out[0] if d == 3))
        return out
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gmsh.model.occ, "fragment", watched)
        loaded = GF.load(gmsh, str(step))
    # (the kernel's own fault, as it is: were it mended one day, this part would show nothing any more)
    assert said[0][:2] == pytest.approx([-flange] * 2, rel=1e-6) and said[0][-1] == pytest.approx(sleeve + 2 * flange, rel=1e-6)
    (row,), (tag,) = loaded["not_joined"], loaded["apart"]
    assert gmsh.model.occ.getMass(3, tag) == pytest.approx(sleeve, rel=1e-9)         # it lies there as drawn
    assert row["part"] == f"P{tag}" and row["why"].endswith("2 of its 3 pieces came out inside out") and len(row["meets"]) == 3
    assert "nobody has said" in loaded["bond_words"]
    assert all(gmsh.model.occ.getMass(d, t) > 0 for d, t in gmsh.model.getEntities(3))
    assert _shared_faces() >= 2                                                        # the duct and its flanges are one model
    stop = _stop(loaded)
    assert stop.kind == "join" and stop.parts == [tag] and f"P{tag}" in str(stop)


@pytest.mark.parametrize(("before", "after", "turned", "adds_up"), [
    (100.0, [100.0], 0, True), (100.0, [60.0, 40.0], 0, True),
    (100.0, [120.0, -20.0], 1, True),           # a hollow given back as a body of its own: the sum alone says nothing
    (100.0, [100.04, -0.04], 1, True),          # however small it is
    (100.0, [120.0], 0, False),                 # it has swallowed its neighbour
    (100.0, [100.0, -2e-14, 3e-11], 0, True),   # pieces that hold nothing: rounding, either way
    (100.0, [-100.0], 1, False), (-100.0, [100.0], 1, False), (-100.0, [-120.0, 20.0], 1, True),
    (-100.0, [-100.0], 0, True), (-100.0, [-60.0, -40.0], 0, True),      # drawn inside out in the file, and as it was
    (0.0, [0.0], 0, True)])
def test_a_piece_the_other_way_round_than_its_body_is_seen_whatever_the_sum_says(before, after, turned, adds_up):
    pieces = [(3, k) for k in range(len(after))]
    assert len(PREP._turned(before, pieces, after.__getitem__, lambda _k: 200.0)) == turned
    assert PREP._conserved(before, pieces, after.__getitem__) is adds_up


def test_a_body_with_a_face_in_it_that_bounds_nothing_is_not_closed_though_its_volume_is_right(g):
    occ = g.model.occ
    g.model.add("inner face")
    box, other = occ.addBox(0, 0, 0, 10, 10, 10), occ.addBox(20, 0, 0, 10, 10, 10)
    barrel, ball = occ.addCylinder(40, 0, 0, 0, 0, 10, 3), occ.addSphere(60, 0, 0, 4)            # (seams, and ends of no length)
    occ.fragment([(3, box)], [(2, occ.addRectangle(2, 2, 5, 4, 4))])
    occ.synchronize()
    bodies = PREP._bodies(g)
    assert {t: PREP._open_skin(b) for t, b in bodies.items()} == {box: 1, other: 0, barrel: 0, ball: 0}
    volume = PREP._volumes_once(g)
    assert volume(box) == pytest.approx(1000.0) and PREP._broken_pieces(g, volume, set(bodies)) == {box}


def _row_of_blocks(g):
    """1 and 2 overlap, 3 only touches 2, 4 stands alone, the bar 5 goes through the plate 6 (a frame and a plug)."""
    occ = g.model.occ
    for x, y, z, dx, dy, dz in ((0, 0, 0, 10, 10, 10), (8, 0, 0, 10, 10, 10), (18, 0, 0, 5, 10, 10), (100, 0, 0, 4, 4, 4),
                                (0, 50, 0, 30, 10, 10), (14, 45, -5, 2, 20, 20)):
        occ.addBox(x, y, z, dx, dy, dz)
    occ.synchronize()


@pytest.mark.parametrize("leave", [[], [2]])
def test_every_body_is_followed_through_the_join_by_the_tags_it_has_after_it(g, leave):
    def rebuild():
        g.model.remove()
        g.model.add("blocks")
        _row_of_blocks(g)

    g.model.add("blocks")
    _row_of_blocks(g)
    occ = g.model.occ
    drawn = {t: (occ.getMass(3, t), occ.getCenterOfMass(3, t)) for _d, t in g.model.getEntities(3)}
    faces = len(g.model.getEntities(2))
    got = PREP.bond(g, rebuild, leave=leave)
    assert got["as_drawn"] == {"bodies": 6, "faces": faces} and faces == 36
    assert set(got["bodies"]) == set(drawn)
    assert {v for now in got["bodies"].values() for v in now} == {t for _d, t in g.model.getEntities(3)}
    for t, now in got["bodies"].items():            # (by size and place, not by number: a number can be given again)
        held = [(occ.getMass(3, v), occ.getCenterOfMass(3, v)) for v in now]
        volume = sum(v for v, _c in held)
        assert volume == pytest.approx(drawn[t][0])
        assert [sum(v * c[i] for v, c in held) / volume for i in range(3)] == pytest.approx(drawn[t][1])
    assert {t: len(now) for t, now in got["bodies"].items()} == {1: 1 if leave else 2, 2: 1 if leave else 2, 3: 1, 4: 1, 5: 3, 6: 2}
    assert len(set(got["bodies"][1]) & set(got["bodies"][2])) == (0 if leave else 1)
    assert got["bodies"][4] == [4] and (not leave or got["bodies"][2] == [2])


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
    # (the look at the fragment, at the part as drawn because of it, and at the fragment without it: nothing twice)
    calls = _biggest_loses_a_face(monkeypatch, (1,))
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is True and calls == [1, 2, 3]
    (apart,) = loaded["apart"]
    assert "no longer close" in loaded["not_joined"][0]["why"]
    assert abs(gmsh.model.occ.getMass(3, apart) - max(vols.values())) < 1e-6 * vols["tube"]
    assert all(n > 0 for n in _meshes().values())


def _biggest_loses_a_face(monkeypatch, looks):
    """The part of most volume is held by a third of its triangles at these looks (1: the first); the looks made."""
    real, calls = PREP._volumes_in_triangles, []

    def look(gm, *how):
        held = real(gm, *how)
        calls.append(len(calls) + 1)
        most = max(held, key=lambda v: abs(held[v][0]))
        return {v: (0.3 * a if len(calls) in looks and v == most else a, off) for v, (a, off) in held.items()}
    monkeypatch.setattr(PREP, "_volumes_in_triangles", look)
    return calls


def test_a_part_its_triangles_do_not_hold_as_drawn_is_joined_all_the_same(g, tmp_path, monkeypatch):
    """It says nothing about the join."""
    step = tmp_path / "bolted.step"
    _assembly(step)
    calls = _biggest_loses_a_face(monkeypatch, (1, 2))
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is True and "apart" not in loaded and calls == [1, 2]
    assert _shared_faces() > 0


def test_sound_parts_are_drawn_once_for_their_join(g, tmp_path, monkeypatch):
    step = tmp_path / "bolted.step"
    _assembly(step)
    calls = _biggest_loses_a_face(monkeypatch, ())
    assert GF.load(gmsh, str(step))["bonded"] is True and calls == [1]


def test_sound_parts_and_their_fragment_are_never_called_broken(g, tmp_path):
    step = tmp_path / "bolted.step"
    _assembly(step)
    loaded = GF.load(gmsh, str(step))
    assert loaded["bonded"] is True and "apart" not in loaded
    assert PREP._broken_pieces(gmsh, PREP._volumes_once(gmsh)) == set()
    assert PREP._broken_pieces(gmsh, PREP._volumes_once(gmsh), {t for _d, t in gmsh.model.getEntities(3)}) == set()


def _blocks(path: Path, places) -> None:
    """10 mm blocks at these x, each its own body (`places`), as a STEP."""
    gmsh.model.add("blocks")
    for x in places:
        gmsh.model.occ.addBox(x, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.write(str(path))
    gmsh.model.remove()


def _numbered() -> list:
    """Every face with its number, middle and edges, and every edge with its ends: what a plan names."""
    m, o = gmsh.model, gmsh.model.occ
    return [(d, t, [round(x, 6) for x in o.getCenterOfMass(d, t)], sorted(abs(b) for _e, b in m.getBoundary([(d, t)], combined=False)))
            for d in (2, 1) for _d, t in m.getEntities(d)]


def test_a_join_takes_its_bodies_off_the_lists_without_searching_all_the_others(g, tmp_path, monkeypatch):
    """A thousand blocks: 200 s of that search beside 20 s of joining. Its numbers are the ones gmsh gives by itself."""
    _blocks(tmp_path / "row.step", [0, 10, 20])
    real, how = gmsh.model.occ.fragment, []

    def fragment(*a, **k):
        how.append(gmsh.option.getNumber("Geometry.OCCFastUnbind"))
        return real(*a, **k)
    monkeypatch.setattr(gmsh.model.occ, "fragment", fragment)
    was = gmsh.option.getNumber("Geometry.OCCFastUnbind")
    assert GF.load(gmsh, str(tmp_path / "row.step"))["bonded"] is True and _shared_faces() == 2
    assert how == [2.0] and gmsh.option.getNumber("Geometry.OCCFastUnbind") == was
    quick = _numbered()
    gmsh.model.remove()
    GF.load(gmsh, str(tmp_path / "row.step"), scene={"loaded": {}})
    assert how == [2.0, was] and _numbered() == quick


def test_a_part_left_out_of_the_join_keeps_the_faces_it_shares_with_the_joined_ones(g, tmp_path):
    """Read from a file whose bodies share faces already: taken off gmsh's lists unasked, such a face was gone from the
    part left out."""
    gmsh.model.add("row")
    row = [gmsh.model.occ.addBox(10 * i, 0, 0, 10, 10, 10) for i in range(4)]
    gmsh.model.occ.fragment([(3, row[0])], [(3, t) for t in row[1:]])
    gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
    gmsh.model.occ.synchronize()
    assert not PREP._theirs_alone(gmsh, [1, 3, 4, 5]) and PREP._theirs_alone(gmsh, [5])
    PREP._fragment(gmsh, [1, 3, 4, 5], 0.0, PREP.NUMBERS)
    left = [t for _d, t in gmsh.model.getBoundary([(3, 2)], combined=False, oriented=False)]
    assert len(left) >= 6 and all(gmsh.model.occ.getMass(2, t) > 0 for t in left)
    assert all(n > 0 for n in _meshes(4.0).values())


def _roller(path: Path) -> None:
    gmsh.model.add("roller")
    gmsh.model.occ.addBox(0, 0, 0, 60, 40, 8)
    gmsh.model.occ.addCylinder(30, 20, 8, 0, 0, 15, 6)
    gmsh.model.occ.addCylinder(30, 20, 23, 0, 0, 5, 2)
    gmsh.model.occ.synchronize()
    gmsh.write(str(path))
    gmsh.model.remove()


def test_a_build_joins_as_the_scene_it_was_planned_on_so_every_number_stays(g, tmp_path):
    """A roller standing on a plate, with a pin on top: its foot is the face it shares with the plate, and kept its number until
    23 Dec, with all new ones after it."""
    _roller(tmp_path / "roller.step")

    def read(scene):
        loaded = GF.load(gmsh, str(tmp_path / "roller.step"), scene=scene)
        got = _numbered()
        gmsh.model.remove()
        return loaded["numbers"], got
    gmsh.model.add("as before")
    gmsh.model.occ.importShapes(str(tmp_path / "roller.step"))
    gmsh.model.occ.fragment([(3, 1)], [(3, 2), (3, 3)])
    gmsh.model.occ.synchronize()
    before = _numbered()
    gmsh.model.remove()
    scene = tmp_path / "scene.json"
    scene.write_text('{"loaded": {"bonded": true}}')
    assert read(scene) == (1, before)
    now, numbers = read(None)
    assert now == PREP.NUMBERS and numbers != before
    scene.write_text(json.dumps({"loaded": {"numbers": now}}))
    assert read(scene) == (now, numbers) == read({"loaded": {"numbers": now}})


def test_only_the_faces_where_parts_meet_are_looked_at_after_a_join(g, tmp_path):
    _blocks(tmp_path / "row.step", [0, 10, 40])
    GF.load(gmsh, str(tmp_path / "row.step"))
    from OCP.TopAbs import TopAbs_FACE

    from meshpipeline.engineer.kernel_drawing import _index
    look = PREP._where_they_meet(PREP._bodies(gmsh))
    assert {v: _index(faces, TopAbs_FACE).Extent() for v, faces in look.items()} == {1: 5, 2: 5}      # (not their far ends)


def test_every_piece_of_a_join_is_judged_under_its_own_number(g, tmp_path):
    """Found again by their faces' middles, three of five pieces of a pipe joint were not known and not judged."""
    step = tmp_path / "bolted.step"
    _assembly(step)
    GF.load(gmsh, str(step))
    tags = [t for _d, t in gmsh.model.getEntities(3)]
    bodies = PREP._bodies(gmsh)
    assert list(bodies) == tags
    assert [PREP._volume(b) for b in bodies.values()] == pytest.approx([gmsh.model.occ.getMass(3, t) for t in tags], rel=1e-3)


def test_a_face_spoilt_by_the_join_is_found(g, tmp_path, monkeypatch):
    """Its triangles run across the part, at a face where it meets another; the same on a face far from any is as drawn."""
    from OCP.BRep import BRep_Tool
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad import occ_box
    from meshpipeline.engineer.kernel_drawing import _index
    real = occ_box.incremental_mesh

    def spoilt_at(x):
        def mesh(shape, *how, **more):
            real(shape, *how, **more)
            faces = _index(shape, TopAbs_FACE)
            for i in range(1, faces.Extent() + 1):
                tri = BRep_Tool.Triangulation_s(TopoDS.Face_s(faces.FindKey(i)), TopLoc_Location())
                nodes = [tri.Node(k) for k in range(1, tri.NbNodes() + 1)]
                if all(abs(n.X() - x) < 1e-6 for n in nodes):
                    for k, n in enumerate(nodes, 1):
                        tri.SetNode(k, gp_Pnt(n.X() + 5.0, n.Y(), n.Z()))
        monkeypatch.setattr(occ_box, "incremental_mesh", mesh)
    _blocks(tmp_path / "row.step", [0, 10])
    GF.load(gmsh, str(tmp_path / "row.step"))
    spoilt_at(20.0)
    assert PREP._broken_pieces(gmsh, PREP._volumes_once(gmsh)) == set()
    assert PREP._broken_pieces(gmsh, PREP._volumes_once(gmsh), {1, 2}) == {2}
    spoilt_at(10.0)
    assert PREP._broken_pieces(gmsh, PREP._volumes_once(gmsh)) == {1, 2}


def test_how_far_two_parts_stand_apart_is_asked_of_their_nearest_faces_only(g, monkeypatch):
    """Of two whole bodies of 1,000 faces the kernel took half a minute, on the way to a stop."""
    import OCP.BRepExtrema as EXT
    o = gmsh.model.occ
    plate = o.addBox(0, 0, 0, 100, 100, 10)
    o.cut([(3, plate)], [(3, o.addCylinder(5 + 10 * i, 5 + 10 * j, -1, 0, 0, 12, 2)) for i in range(10) for j in range(10)])
    ball, lifted = o.addSphere(50, 50, 15.25, 5), o.addBox(200, 0, 0, 10, 10, 10)
    touching, inside, sunk = o.addBox(100, 20, 0, 10, 10, 10), o.addSphere(205, 5, 5, 2), o.addBox(8.5, 8.5, 9, 3, 3, 5)
    o.synchronize()
    real, asked = EXT.BRepExtrema_DistShapeShape, []

    def ask(*a):
        asked.append(a)
        return real(*a)
    monkeypatch.setattr(EXT, "BRepExtrema_DistShapeShape", ask)
    faces = len(gmsh.model.getEntities(2))
    for other in (ball, lifted, touching, inside, sunk):
        gap = gmsh.model.occ.getDistance(3, plate, 3, other)[0]
        assert PREP._between(gmsh, plate, other, [0, 0, 0])["apart_mm"] == pytest.approx(gap, rel=1e-3, abs=1e-6)
    assert faces > 100 and len(asked) < 100
    got = PREP._between(gmsh, plate, ball, [0, 0, 0])
    assert got["apart_mm"] == pytest.approx(0.25, abs=1e-3) and got["at_mm"] == pytest.approx([50, 50, 10.125], abs=0.05)
    assert PREP._between(gmsh, lifted, inside, [1, 2, 3]) == {"at_mm": [1, 2, 3], "apart_mm": 0.0}      # (one within the other)
    assert PREP._between(gmsh, plate, 99, [1, 2, 3])["apart_mm"] is None


def test_every_face_on_the_card_of_a_part_planned_on_before_is_still_that_face_in_its_build(g, tmp_path, monkeypatch):
    """The scene as it was made until 23 Dec, which says nothing of its numbers; the build by this code."""
    from meshpipeline.engineer.routes import gmsh_fea as FEA
    cad, out = tmp_path / "roller.step", tmp_path / "scene"
    out.mkdir()
    _roller(cad)
    gmsh.finalize()
    with monkeypatch.context() as m:
        m.setattr(GF, "load", functools.partial(GF.load, scene={"loaded": {}}))
        m.setattr(PREP.Joined, "put", lambda *_a: 1 / 0)               # (nor did a scene keep its join then)
        FEA._scene({"cad": str(cad), "out": str(out), "unit_to_mm": 1.0})
    scene = json.loads((out / "scene.json").read_text())
    assert scene["loaded"].pop("numbers") == 1
    (out / "scene.json").write_text(json.dumps(scene))

    def moved(of: dict) -> list[str]:
        """The faces of the card that are another face in a build planned on the scene `of`."""
        gmsh.initialize(["-noenv"])
        gmsh.option.setNumber("General.Terminal", 0)
        FEA._prepared(gmsh, {"cad": str(cad), "scene": str(out / "scene.json"), "unit_to_mm": 1.0}, [], of, {"notes": [], "applied": []})
        have = {f"F{t}": gmsh.model.occ.getCenterOfMass(2, t) for _d, t in gmsh.model.getEntities(2)}
        gmsh.finalize()
        return [r["id"] for r in scene["faces"] if have.get(r["id"]) != pytest.approx(r["centre_mm"], abs=1e-2)]
    assert len(scene["faces"]) == 12 and moved(scene) == []
    assert moved({**scene, "loaded": {**scene["loaded"], "numbers": PREP.NUMBERS}})        # (they are, joined as a new one is)
    gmsh.initialize(["-noenv"])
