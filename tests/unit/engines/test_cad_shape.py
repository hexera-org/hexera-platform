# Responsibility: Verify the shape reading (22 Dec: a good mesh of a ball in curved elements read 4% short of it, and
#                 nothing in the code acted on a mesh short of a piece of its part): volumes and gaps are measured on
#                 the elements as they are, the part of them an element's size explains is told from a fault, and a
#                 fault is found with its part, face and place.
# Boundaries: exact shapes (balls, cylinders), small CAD parts built by the real FEA route (a few seconds each).
# Collaborates with: meshpipeline.engines.cad_shape, meshpipeline.engineer.cad_gap, meshpipeline.engineer.routes.gmsh_fea,
#                    meshpipeline.engines.cad_fidelity.
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engines import cad_shape as S


def _on(kind: str, turn: float, seed: int) -> np.ndarray:
    """A triangle of any reasonable shape with its corners on a unit ball or cylinder, an edge turning about `turn`."""
    r = np.random.default_rng(seed)
    a = np.array([0, 2.1, 4.2]) + r.normal(size=3) * 0.35 + r.uniform(0, 6)
    c = np.column_stack([np.cos(a), np.sin(a)]) * turn / np.sqrt(3)
    if kind == "ball":
        t = np.linalg.norm(c, axis=1, keepdims=True)
        return np.concatenate([c / t * np.sin(t), np.cos(t)], axis=1)
    return np.column_stack([np.sin(c[:, 0]), c[:, 1], np.cos(c[:, 0])])


def _onto(p: np.ndarray, kind: str) -> tuple[np.ndarray, np.ndarray]:
    q = p.copy()
    q[..., 1] *= kind == "ball"
    n = q / np.linalg.norm(q, axis=-1, keepdims=True)
    near = n.copy()
    near[..., 1] += p[..., 1] * (kind != "ball")
    return n, near


@pytest.mark.parametrize("kind", ["ball", "cylinder"])
@pytest.mark.parametrize("degrees", [2, 20, 45, 90])
def test_what_the_size_explains_is_the_sag_an_element_must_have(kind, degrees):
    tri = np.stack([_on(kind, np.radians(degrees), s) for s in range(200)])
    g = np.linspace(0, 1, 31)
    everywhere = np.array([[a, b, 1 - a - b] for a in g for b in g if a + b <= 1 + 1e-9])
    for mid in (S.midpoints(tri), _onto(S.midpoints(tri), kind)[1]):
        at = S.on_triangles(tri, mid, everywhere)
        gap = np.linalg.norm(at - _onto(at, kind)[1], axis=2).max(axis=1)
        told = S.size_explains(tri, mid, _onto(S.on_triangles(tri, mid, S._P3), kind)[0])
        assert (gap <= S.ESTIMATE_GOOD_TO * told).all() and (gap >= told / S.ESTIMATE_GOOD_TO).all()


def test_an_element_kept_straight_on_a_curve_leaves_its_whole_sag_and_that_is_its_size():
    tri = np.stack([_on("ball", 0.4, s) for s in range(20)])
    normals = _onto(S.on_triangles(tri, S.midpoints(tri), S._P3), "ball")[0]
    straight = S.size_explains(tri, S.midpoints(tri), normals)
    curved = S.size_explains(tri, _onto(S.midpoints(tri), "ball")[1], normals)
    assert (straight > 20 * curved).all()


def test_volumes_are_those_of_the_elements_as_they_are():
    corner = np.array([[0, 0, 0], [6, 0, 0], [0, 6, 0], [0, 0, 6]], float)
    pairs = [(0, 1), (1, 2), (2, 0), (0, 3), (2, 3), (1, 3)]              # gmsh's order of the midside nodes
    mids = np.array([(corner[a] + corner[b]) / 2 for a, b in pairs])
    tet = np.vstack([corner, mids])[None]
    assert S.tetra_volumes(tet)[0] == pytest.approx(36.0) and S.tetra_volumes(tet[:, :4])[0] == pytest.approx(36.0)
    bowed = tet.copy()
    bowed[0, 4, 2] -= 1.0            # the middle of an edge moved out of the base: the curved base bulges by a third of
    more = S.tetra_volumes(bowed)[0]  # the area it carries (a quadratic edge middle's share of a triangle is 1/3)
    assert more == pytest.approx(36.0 + 18.0 / 3.0)
    solver = bowed[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]]                      # a solver's order: the last two swapped
    assert S.tetra_volumes(solver)[0] == pytest.approx(more)
    cube = np.array([[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0], [0, 0, 2], [2, 0, 2], [2, 2, 2], [0, 2, 2]], float)
    assert S.block_volume(cube, np.arange(8)[None]) == pytest.approx(8.0)
    assert S.block_volume(cube, np.array([[0, 1, 2, 4, 5, 6]])) == pytest.approx(4.0)      # a prism
    apex = np.vstack([cube[:4], [1, 1, 3]])
    assert S.block_volume(apex, np.arange(5)[None]) == pytest.approx(4.0)                 # a pyramid


def test_a_place_is_looked_up_on_its_own_parts_boundary():
    low = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0]], float)
    X = np.vstack([low, low + [0, 0, 1.0]])
    faces = S.Faces(X, np.arange(6).reshape(2, 3), np.array([1, 2]))
    far, which, near = S.nearest(np.array([[1, 1, 0.9], [1, 1, 0.9], [1, 1, 0.9]]), faces, np.array([1, 2, 3]))
    assert far[:2] == pytest.approx([0.9, 0.1]) and which.tolist() == [0, 1, -1] and np.isinf(far[2])
    assert near[0] == pytest.approx([1, 1, 0])


# ------------------------------------------------------------------------------------- the product's own route, small parts
def _cad(tmp_path, name, draw):
    import gmsh
    path = tmp_path / f"{name}.step"
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        draw(gmsh.model.occ)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


def _built(tmp_path, name, draw, size, order):
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.scene import Scene
    run = tmp_path / f"{name}_{size}_{order}"
    route = GmshFea(str(_cad(tmp_path, name, draw)), 1.0)
    route.scene(run)
    got = route.build(run, "b1", [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": order},
                                  {"id": "C2", "op": "size", "where": ["all"], "size_mm": size}])
    assert got.ok, got.error
    return Scene(run / "scene" / "scene.json"), MeshFacts(run / "builds" / "b1" / "mesh_facts.json")


def _ball(o):
    o.addSphere(0, 0, 0, 12)


def _plate(o):
    return o.addBox(0, 0, 0, 60, 40, 8)


def _with_boss(o):
    o.fuse([(3, _plate(o))], [(3, o.addCylinder(30, 20, 0, 0, 0, 11, 3))])


def test_a_ball_is_short_by_its_elements_size_and_that_is_no_fault(tmp_path):
    from meshpipeline.engineer import cad_gap as GAP
    exact = 4.0 / 3.0 * np.pi * 12 ** 3
    scene, mesh = _built(tmp_path, "ball", _ball, 5.0, 2)
    gap, volume = GAP.against_cad(scene, mesh)
    assert volume["cad_mm3"] == pytest.approx(exact, rel=1e-4)
    assert abs(volume["off_pct"]) < 0.2 and gap["max_mm"] < 0.05               # curved elements, measured curved
    assert GAP.faults(gap, volume) == []
    scene, mesh = _built(tmp_path, "ball", _ball, 5.0, 1)
    gap, volume = GAP.against_cad(scene, mesh)
    assert volume["off_pct"] < -3.0                                             # flat elements: 5% of it is not there...
    assert abs(volume["beyond_size_pct"]) < 0.1 * abs(volume["off_pct"])        # ...and their size is why
    assert volume["parts"][0]["half_the_size_leaves_pct"] == pytest.approx(volume["size_explains_pct"] / 4, rel=0.05)
    assert GAP.faults(gap, volume) == []


def test_flat_elements_round_a_hole_fill_some_of_it_and_that_is_their_size_too(tmp_path):
    # (a hole's wall is wound the other way in the CAD: read with the plate's side of it, the sign of what is lost flips)
    from meshpipeline.engineer import cad_gap as GAP
    scene, mesh = _built(tmp_path, "hole", lambda o: o.cut([(3, _plate(o))], [(3, o.addCylinder(30, 20, -1, 0, 0, 10, 9))]),
                         6.0, 1)
    gap, volume = GAP.against_cad(scene, mesh)
    assert volume["off_pct"] > 0.1 and volume["beyond_size_pct"] == pytest.approx(0.0, abs=0.02)
    assert GAP.faults(gap, volume) == []


def test_two_parts_that_share_a_curved_face_lose_there_what_the_other_gains(tmp_path):
    from meshpipeline.engineer import cad_gap as GAP

    def pin_in_plate(o):
        o.fragment([(3, _plate(o))], [(3, o.addCylinder(30, 20, 0, 0, 0, 8, 9))])
    scene, mesh = _built(tmp_path, "pin", pin_in_plate, 6.0, 1)
    gap, volume = GAP.against_cad(scene, mesh)
    pin, plate = sorted(volume["parts"], key=lambda p: p["off_pct"])
    assert pin["off_pct"] < -0.5 and plate["off_pct"] > 0.05 and abs(volume["off_pct"]) < 0.01
    assert all(abs(p["beyond_size_pct"]) < 0.05 for p in (pin, plate)) and GAP.faults(gap, volume) == []


def test_a_piece_of_the_part_that_is_not_in_the_mesh_is_a_fault_at_its_place(tmp_path):
    from meshpipeline.engineer import cad_gap as GAP
    truth, own = _built(tmp_path, "boss", _with_boss, 5.0, 1)
    gap, volume = GAP.against_cad(truth, own)
    assert GAP.faults(gap, volume) == []
    _plain, mesh = _built(tmp_path, "plate", _plate, 5.0, 1)
    faces = {f["tag"] for f in truth.facts["faces"]}
    mesh.MF = np.where(np.isin(mesh.MF, list(faces)), mesh.MF, min(faces))
    gap, volume = GAP.against_cad(truth, mesh)
    found = GAP.faults(gap, volume)
    missing = next(f for f in found if f["what"] == GAP.MISSING)
    assert missing["mm"] == pytest.approx(3.0, abs=0.01) and missing["part"] == "P1" and missing["face"].startswith("F")
    x, y, z = missing["at_mm"]
    assert np.hypot(x - 30, y - 20) < 3.01 and z == pytest.approx(11.0, abs=0.01)
    miss = GAP.fault_miss(missing)
    assert miss["where"]["at_mm"] == missing["at_mm"] and miss["unit"] == " mm" and 0 < miss["short"] <= 1



def _bar_in_two(joined: bool):
    """A bar whose long sides lean in under its top, drawn as two halves: their tops are two faces of one plane - or one, where
    a script fused them (gmsh joins them unless told not to)."""
    def draw(o):
        import gmsh
        gmsh.option.setNumber("Geometry.OCCUnionUnify", int(joined))
        halves = []
        for x in (0, 6):
            ring = [o.addPoint(x, y, z) for y, z in ((0, 6), (10, 6), (8, 0), (2, 0))]
            face = o.addPlaneSurface([o.addCurveLoop([o.addLine(a, b) for a, b in zip(ring, ring[1:] + ring[:1], strict=True)])])
            halves.append(next(e for e in o.extrude([(2, face)], 6, 0, 0) if e[0] == 3))
        o.fuse(halves[:1], halves[1:])
    return draw


def test_a_mesh_on_two_faces_of_one_plane_that_a_script_joined_is_on_the_cad(tmp_path):
    # (23 Dec: the script's fuse joined faces of one plane, every triangle on them was named with one of the two, and
    # those on the other read an element's size off the CAD: a right mesh was refused)
    from meshpipeline.engineer import cad_gap as GAP
    truth, own = _built(tmp_path, "halves", _bar_in_two(False), 2.0, 2)
    one, mesh = _built(tmp_path, "joined", _bar_in_two(True), 2.0, 2)
    assert (len(truth.facts["faces"]), len(one.facts["faces"])) == (10, 6)
    # (named as a script's faces are: by the nearest middle)
    middle = lambda s: np.array([f["centre_mm"] for f in s.facts["faces"]], float)      # noqa: E731
    near = np.linalg.norm(middle(one)[:, None] - middle(truth)[None], axis=2).argmin(axis=1)
    named = {a["tag"]: truth.facts["faces"][k]["tag"] for a, k in zip(one.facts["faces"], near, strict=True)}
    mesh.MF = np.array([named[int(f)] for f in mesh.MF])
    for m in (own, mesh):
        gap, volume = GAP.against_cad(truth, m)
        assert gap["max_mm"] < 1e-3 and not gap["spots"] and GAP.faults(gap, volume) == []


def test_a_triangle_that_keeps_the_name_of_a_face_joined_away_is_on_the_cad(tmp_path):
    # (23 Dec: the two walls of a slit are joined, and each leaves its name on one triangle of the face beside it)
    from meshpipeline.engineer import cad_gap as GAP
    scene, mesh = _built(tmp_path, "joined", _bar_in_two(True), 2.0, 2)
    top, side = (next(f["tag"] for f in scene.facts["faces"] if abs(f["centre_mm"][k] - v) < 1e-6) for k, v in ((2, 6.0), (1, 1.0)))
    mesh.MF = np.array(mesh.MF)
    middle = mesh.MX[mesh.MT].mean(axis=1)
    mesh.MF[mesh.MF == side] = -1
    mesh.MF[np.where(mesh.MF == top, middle[:, 1], np.inf).argmin()] = side
    gap, _volume = GAP.against_cad(scene, mesh)
    assert gap["max_mm"] < 1e-3 and not gap["spots"]


def test_a_wall_that_stands_on_the_wrong_one_of_two_near_faces_is_off_the_cad(tmp_path):
    # (each of its places lies on the CAD: on the slot's other wall, which faces the other way)
    from meshpipeline.engineer import cad_gap as GAP
    scene, mesh = _built(tmp_path, "slot", lambda o: o.cut([(3, _plate(o))], [(3, o.addBox(30, -1, 3, 1, 42, 9))]), 3.0, 1)
    assert GAP.faults(*GAP.against_cad(scene, mesh)) == []
    wall = next(f["tag"] for f in scene.facts["faces"] if abs(f["centre_mm"][0] - 30) < 1e-6 and f["area_mm2"] < 250)
    moved = np.unique(mesh.MT[mesh.MF == wall])
    mesh.MX = np.array(mesh.MX, float)
    mesh.MX[moved, 0] = 31.0
    gap, volume = GAP.against_cad(scene, mesh)
    assert gap["max_mm"] == pytest.approx(1.0, abs=1e-6)
    assert any(f["what"] == GAP.LEFT and f["mm"] == pytest.approx(1.0, abs=1e-3) for f in GAP.faults(gap, volume))


def test_a_part_read_from_triangles_is_held_to_what_they_enclose(tmp_path):
    from meshpipeline.engineer import cad_gap as GAP
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.scene import Scene

    def stl(name, draw):
        import gmsh
        step, path = _cad(tmp_path, name, draw), tmp_path / f"{name}.stl"
        gmsh.initialize(["-noenv"], interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.occ.importShapes(str(step))
            gmsh.model.occ.synchronize()
            gmsh.option.setNumber("Mesh.MeshSizeMax", 3.0)
            gmsh.model.mesh.generate(2)
            gmsh.write(str(path))
        finally:
            gmsh.finalize()
        return path
    from meshpipeline.engineer.mesh_facts import MeshFacts
    run, route = tmp_path / "run", GmshFea(str(stl("boss", _with_boss)), 1.0)
    route.scene(run)
    got = route.build(run, "b1", [{"id": "C2", "op": "size", "where": ["all"], "size_mm": 3.0}])
    assert got.ok, got.error
    scene, mesh = Scene(run / "scene" / "scene.json"), MeshFacts(run / "builds" / "b1" / "mesh_facts.json")
    gap, volume = GAP.against_cad(scene, mesh)
    assert abs(volume["beyond_size_pct"]) < 0.1 and GAP.faults(gap, volume) == []
    _plain, short = _built(tmp_path, "plate", _plate, 3.0, 1)
    short.MF = np.full(len(short.MF), scene.facts["faces"][0]["tag"])
    found = GAP.faults(*GAP.against_cad(scene, short))
    assert {GAP.MISSING, GAP.VOLUME} <= {f["what"] for f in found}


def test_a_part_too_thin_all_over_is_a_fault_by_its_volume_with_the_face_it_is_on(tmp_path):
    from meshpipeline.engineer import cad_gap as GAP
    truth, _own = _built(tmp_path, "plate", _plate, 5.0, 1)
    _t, mesh = _built(tmp_path, "thin", lambda o: o.addBox(0, 0, 0, 60, 40, 7.8), 5.0, 1)
    gap, volume = GAP.against_cad(truth, mesh)
    assert gap["spots"] == [] and gap["missed"] == []                 # 0.2 mm is no place past a quarter of 5 mm elements
    fault, = GAP.faults(gap, volume)
    assert fault["what"] == GAP.VOLUME and fault["pct"] == pytest.approx(-2.5, abs=0.1) and fault["part"] == "P1"
    assert fault["at_mm"][2] == pytest.approx(7.8, abs=0.01) and fault["mm_there"] == pytest.approx(0.2, abs=0.01)


# ----------------------------------------------------------------------------------------- the check after the engineer
def _delivery(tmp_path, panel):
    (tmp_path / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer"}, "engineer": {"panel": panel}}))


def test_the_delivery_holds_a_solid_to_what_its_size_explains_and_no_fixed_percentage(tmp_path):
    from meshpipeline.engines import cad_fidelity as CF
    _delivery(tmp_path, {"volume": {"off_pct": -5.0, "size_explains_pct": -4.9, "beyond_bar_pct": 0.2}})
    good = CF.solid_volume(tmp_path, {}, CF._empty(), 1.0, 0.95)
    assert abs(good["beyond_size"]) < good["beyond_bar"] and good["faults"] == []
    _delivery(tmp_path, {"volume": {"off_pct": -0.5, "size_explains_pct": 0.0, "beyond_bar_pct": 0.1},
                         "shape_faults": [{"what": "x", "mm": 3.0, "at_mm": [30, 20, 11], "face": "F7"}]})
    bad = CF.solid_volume(tmp_path, {}, CF._empty(), 1.0, 0.995)
    assert abs(bad["beyond_size"]) > bad["beyond_bar"]
    said = CF.concerns({"verdicts": {"volume": CF.CONCERN}, "volume": {"what": "solid", "error": -0.005, **bad}})
    assert said == ["The mesh's volume is 0.50% smaller than your CAD's, more than its element size explains: a piece of "
                    "your part is missing from the mesh, or its surface is off its place; 3 mm off near (30, 20, 11) mm."]


def test_what_the_size_costs_is_said_on_a_delivery_that_lost_enough_to_be_measured():
    from meshpipeline.engines import cad_fidelity as CF

    def said(error, verdict=CF.PASS):
        return CF.what_the_size_costs({"verdicts": {"volume": verdict}, "volume": {
            "what": "solid", "error": error, "size_explains": error, "beyond_size": 0.0, "beyond_bar": 0.002}})
    assert said(-0.058).startswith("The mesh's volume is 5.8% smaller than your CAD's: that is what elements of this size")
    assert said(0.004).startswith("The mesh's volume is 0.40% larger than your CAD's")
    assert said(-0.0002) == "" and said(-0.058, CF.CONCERN) == "" and CF.what_the_size_costs(None) == ""
    assert CF.what_the_size_costs({"verdicts": {"volume": CF.PASS}, "volume": {"what": "fluid", "error": -0.02}}) == ""


def test_a_mesh_short_of_its_part_is_never_called_sound():
    from meshpipeline.application.final_result import _cad_fidelity_lines
    short = " ".join(_cad_fidelity_lines({"items": ["a piece is missing"], "verdicts": {"volume": "concern"}}))
    assert "sound" not in short and "Do not rely on results near these places" in short
    coarse = " ".join(_cad_fidelity_lines({"items": ["the wall is off"], "verdicts": {"mesh_to_cad": "concern"}}))
    assert "sound" not in coarse and "a finer mesh there follows the CAD more closely" in coarse


# --------------------------------------------------------------------------------------------- inside the engineer's loop
def test_a_shape_fault_is_a_catch_of_the_product_check_with_its_own_place():
    from meshpipeline.engineer import cad_gap as GAP
    from meshpipeline.engineer import session as SE
    from meshpipeline.engines.fea_engineer import final_check
    fault = {"what": GAP.MISSING, "mm": 3.0, "element_mm": 5.0, "at_mm": [30, 20, 11], "part": "P1", "face": "F7"}
    facts = {"quality": {"min": 0.3, "inverted": 0}, "shape_faults": [fault],
             "bad_elements": {"under_floor": 0, "worst": [{"at_mm": [1, 1, 1], "touches": ["F1"]}]}}
    s = SE.EngineerSession.__new__(SE.EngineerSession)
    s.final_check, s.s, s._floor_lines = final_check, {}, lambda: []
    miss, = s._final_misses({}, SimpleNamespace(facts=facts))
    assert miss["where"] == {"at_mm": [30, 20, 11], "touches": ["F7"], "part": "P1"} and "under_floor" not in miss
    assert s._floor_line(miss) == "A piece of the part is missing from the mesh: measured 3.0 mm at F7."
    # a build that brings the piece nearer is a gain, and one with a fault never beats one without
    nearer = GAP.fault_miss({**fault, "mm": 1.0})
    assert SE._check_miss([miss]) > SE._check_miss([nearer]) > SE._check_miss([]) == 0.0
    assert final_check({}, {"quality": {"min": 0.3, "inverted": 0}, "shape_faults": []}) == []


# ------------------------------------------------------------------------------------------------------------- the viewer
def test_the_viewer_reads_a_curved_elements_middle_where_it_is(tmp_path):
    """The distance-to-CAD colours: read at the corners' plane, a good curved mesh of a ball was shown a millimetre off."""
    from meshpipeline.engines.gmsh.viewer_surface import read_msh
    _built(tmp_path, "ball", _ball, 5.0, 2)
    mesh = read_msh(tmp_path / "ball_5.0_2" / "builds" / "b1", by_face=True)
    scale = 12.0 / np.linalg.norm(mesh["points"], axis=1).max()
    for name, polys in mesh["patches"]:
        middle = mesh["middles"][name]
        assert len(middle) == len(polys)
        assert np.abs(np.linalg.norm(middle, axis=1) * scale - 12.0).max() < 0.05
        flat = mesh["points"][np.asarray(polys)].mean(axis=1)
        assert (12.0 - np.linalg.norm(flat, axis=1) * scale).max() > 0.2


def _bent_strip(n: int, R: float = 10.0, long: float = 20.0) -> tuple[np.ndarray, np.ndarray]:
    """A quarter of a tube drawn with n flats, wound outward."""
    a = np.linspace(0.0, np.pi / 2.0, n + 1)
    ring = np.stack([R * np.cos(a), R * np.sin(a)], axis=1)
    X = np.vstack([np.column_stack([ring, np.full(n + 1, z)]) for z in (0.0, long)])
    k, up = np.arange(n), n + 1
    return X, np.vstack([np.stack([k, k + 1, k + 1 + up], 1), np.stack([k, k + 1 + up, k + up], 1)])


def test_no_fault_smaller_than_the_drawings_own_error_is_told_and_only_where_it_is_that_far_off():
    # a sound fine mesh held to a drawing whose one flat stands 0.76 mm off the tube (a kernel that missed its sag)
    R = 10.0
    X, T = _bent_strip(200, R)
    CX, CT = _bent_strip(4, R)
    sag = R * (1.0 - np.cos(np.pi / 16.0))
    told = S.Read(X[T], None, S.Faces(CX, CT, by_face=False))
    assert told.beyond.max() > 0.5 * sag                         # (taken at its word, the drawing makes a fault)
    known = S.Read(X[T], None, S.Faces(CX, CT, off=np.full(len(CT), sag)))
    assert known.gap.max() > 0.5 * sag and known.beyond.max() < 1e-3 * sag
    # where the drawing is true, the same gap is a fault still
    off = np.where(X[T].mean(axis=1)[:, 0] > X[T].mean(axis=1)[:, 1], 1, 0)
    half = np.where(CX[CT].mean(axis=1)[:, 0] > CX[CT].mean(axis=1)[:, 1], sag, 0.0)
    part = S.Read(X[T], None, S.Faces(CX, CT, off=half))
    assert part.beyond[off == 1].max() < 1e-3 * sag and part.beyond[off == 0].max() > 0.5 * sag


def test_a_drawing_with_no_surface_at_hand_says_how_far_off_it_may_be():
    R = 10.0
    X, T = _bent_strip(8, R)
    sag = R * (1.0 - np.cos(np.pi / 32.0))
    inner = S.drawn_within(X, T)[2:6]                            # (the outer flats have no neighbour to turn from)
    assert (inner >= sag).all() and (inner < 5.0 * sag).all()
    X, T = _bent_strip(1, R)
    assert S.drawn_within(X, T).max() < 1e-9                     # (two triangles in one plane: flat, as far as it says)


def test_how_thick_a_part_is_is_read_straight_through_it():
    lo, hi = np.zeros(3), np.array([10.0, 20.0, 0.25])
    v = np.array([[x, y, z] for z in (lo[2], hi[2]) for y in (lo[1], hi[1]) for x in (lo[0], hi[0])])
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    tri = np.array([v[list(t)] for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])
    up = np.array([0.0, 0.0, 1.0])
    assert abs(S.through(tri, np.array([3.0, 4.0, 0.25]), up) - 0.25) < 1e-12
    assert S.through(tri, np.array([3.0, 4.0, 0.25]), -up) is None


def test_a_curved_border_drawn_as_a_chord_is_off_on_both_its_sides():
    # a round face (0) and the flat one across its end (1), each with nodes of its own: only the round one's
    # triangles stand off their face, and the flat one lacks the sliver between the chord and the curve
    X = np.array([[0, 0, 0], [1, 0, 0], [0, 0, 1], [1, 0, 1], [0, 0, 0], [1, 0, 0], [0.5, 1, 0], [2, 1, 0]], float)
    T = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 5], [5, 6, 7]])
    out = S.off_at_borders(X, T, np.array([0.3, 0.2, 0.0, 0.0]), 1e-9)
    assert out.tolist() == [0.3, 0.2, 0.3, 0.0]                  # (an inner edge hands nothing on)
    # a border with nothing on its other side: a face that was not drawn, which goes on for as far as it reaches
    out = S.off_at_borders(X, T, np.array([0.3, 0.2, 0.0, 0.0]), 1e-9, 0.05)
    assert out.tolist() == [0.3, 0.2, 0.3, 0.05]


def test_a_surface_with_a_face_gone_is_open_even_when_what_is_left_balances():
    # (22 Dec: a tube without its outside read as closed, its area vectors cancelling, and a sound mesh was refused)
    n, L = 48, 30.0
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    X, T = [], []

    def add(P, tris):
        at = sum(len(p) for p in X)
        X.append(np.asarray(P, float))
        T.append(np.asarray(tris) + at)
    j = np.arange(n)
    k = (j + 1) % n
    ring = lambda r, z: np.stack([r * np.cos(t), r * np.sin(t), np.full(n, z)], axis=1)      # noqa: E731
    out = np.vstack([np.stack([j, k, k + n], 1), np.stack([j, k + n, j + n], 1)])
    add(np.vstack([ring(10, 0), ring(10, L)]), out)
    add(np.vstack([ring(8, 0), ring(8, L)]), out[:, ::-1])
    add(np.vstack([ring(8, L), ring(10, L)]), out[:, ::-1])
    add(np.vstack([ring(8, 0), ring(10, 0)]), out)
    X, faces = np.vstack(X), T
    v, opening = S.surface_volume(X, np.vstack(faces))
    assert opening < 1e-9 and abs(v / (np.pi * 36 * L) - 1) < 1e-3
    assert S.surface_volume(X, np.vstack(faces[1:]))[1] > 0.1


def _tube(n: int, outer: float, wall: float, long: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A tube of n flat sides: nodes, triangles wound out of it, which of its four faces each is on (each has nodes of its
    own): outside 1, inside 2, the ends 3 and 4."""
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    j = np.arange(n)
    k = (j + 1) % n
    out = np.vstack([np.stack([j, k, k + n], 1), np.stack([j, k + n, j + n], 1)])
    ring = lambda r, z: np.stack([r * np.cos(t), r * np.sin(t), np.full(n, z)], axis=1)      # noqa: E731
    r = outer - wall
    X = np.vstack([ring(outer, 0), ring(outer, long), ring(r, 0), ring(r, long), ring(r, long), ring(outer, long),
                   ring(r, 0), ring(outer, 0)])
    T = np.vstack([out, out[:, ::-1] + 2 * n, out[:, ::-1] + 4 * n, out + 6 * n])
    return X, T, np.repeat([1, 2, 3, 4], 2 * n)


def test_an_element_deeper_than_half_a_thin_wall_is_held_to_its_own_side_of_it():
    # (22 Dec: tubes 1.5 mm thick read a quarter short of what their size leaves, and sound meshes were called off)
    R, wall, long = 15.0, 1.5, 12.0
    X, T, side = _tube(720, R, wall, long)
    cad = S.Faces(X, T, by_face=True, side=side)
    x, t, on = _tube(8, R, wall, long)                     # (their middles lie 1.14 mm deep in the 1.5 mm wall)
    true = np.pi * (R ** 2 - (R - wall) ** 2) - 0.5 * 8 * np.sin(np.pi / 4) * (R ** 2 - (R - wall) ** 2)
    known = S.Read(x[t], None, cad, side=on)
    assert abs(known.lost_to_size.sum() / long / true - 1.0) < 0.15
    assert known.gap[on == 1].max() == pytest.approx(R * (1 - np.cos(np.pi / 8)), rel=1e-3) and not known.beyond.any()
    assert abs(S.Read(x[t], None, cad).lost_to_size.sum() / long / true - 1.0) > 0.3       # (the nearest face, whichever)
    # the way a face's own triangles are wound does not matter: a mesher winds them along the face, not out of the part
    turned = t.copy()
    turned[on == 1] = turned[on == 1][:, ::-1]
    assert np.allclose(S.Read(x[turned], None, cad, side=on).lost_to_size.sum(), known.lost_to_size.sum())
    # a triangle whose corners are not on the face it is said to be on is held to the nearest one
    wrong, plain = S.Read(x[t], None, cad, side=np.where(on == 3, 4, on)), S.Read(x[t], None, cad)
    assert np.allclose(wrong.gap[on == 3], plain.gap[on == 3]) and wrong.gap[on == 3].max() < wall
    # ...and one that is nowhere near the face it names is not sent there
    near = S.Read(x[t] + [0.0, 0.0, 0.01], None, cad, side=np.where(on == 3, 4, on)).gap[on == 3]
    assert near.max() < 2 * wall
    # ...and a flat end is not off for the round rim its elements cut straight across: the wall there says that
    assert known.gap[on == 3].max() < 1e-6


def test_the_checks_own_drawing_adds_its_solids_up_whichever_way_each_is_wound():
    from meshpipeline.engines import cad_fidelity as FID
    X1, T1, _s = _tube(360, 15.0, 1.5, 12.0)
    X2, T2, _s = _tube(360, 5.0, 2.0, 40.0)
    cad = FID.Surface(np.vstack([X1, X2]), np.vstack([T1, T2[:, ::-1] + len(X1)]))
    assert FID.volume_of_solids(cad) is None                # (whose triangles are whose is not told)
    cad.solid = np.repeat([0, 1], [len(T1), len(T2)])
    want = np.pi * ((15.0 ** 2 - 13.5 ** 2) * 12.0 + (5.0 ** 2 - 3.0 ** 2) * 40.0)
    assert FID.volume_of_solids(cad) == pytest.approx(want, rel=1e-5)
    cad.tris, cad.solid = cad.tris[720:], cad.solid[720:]   # (without the first one's outside)
    assert FID.volume_of_solids(cad) is None


def test_solids_that_fill_the_same_space_are_told_from_ones_that_only_touch():
    from meshpipeline.engines import cad_fidelity as FID

    def box(lo, hi):
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        X = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * (hi - lo) + lo
        return X, np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                            [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])

    def both(a, b):
        s = FID.Surface(np.vstack([a[0], b[0]]), np.vstack([a[1], b[1] + 8]))
        s.solid = np.repeat([0, 1], 12)
        return s
    one = box((0, 0, 0), (2, 2, 2))
    assert not FID.solids_overlap(both(one, box((2, 0, 0), (4, 2, 2))))            # (a face between them)
    assert not FID.solids_overlap(both(one, box((5, 0, 0), (6, 2, 2))))
    assert FID.solids_overlap(both(one, box((0.5, 0.5, 0.5), (1.5, 1.5, 1.5))))    # (one inside the other)
    assert FID.solids_overlap(both(one, box((1.9, 0.2, 0.2), (4, 1.0, 1.0))))
    assert FID.solids_overlap(both(box((0, 0, 0), (9, 1, 1)), box((4, -4, 0.2), (5, 5, 0.8))))   # (crossing bars)


def test_a_search_process_killed_for_memory_is_seen_at_once(monkeypatch):
    """multiprocessing's Pool waited for it for ever, until the run's own silence rule stopped it 20 minutes later."""
    monkeypatch.setattr(S, "ON_ITS_OWN", True)
    monkeypatch.setattr(S, "ONE_WORKER_PLACES", 10)
    monkeypatch.setattr(S, "_workers", lambda: 2)
    tri = np.array([[[0.0, 0, 0], [1, 0, 0], [0, 1, 0]]])
    points = np.random.default_rng(0).random((5000, 3))
    far, which, _at = S.nearest(points, tri)
    assert np.isfinite(far).all() and not which.any()                       # two processes answer as one does
    monkeypatch.setattr(S, "_job", _killed)
    with pytest.raises(MemoryError, match="killed"):
        S.nearest(points, tri)


def _killed(_i):
    import os
    import signal
    os.kill(os.getpid(), signal.SIGKILL)
