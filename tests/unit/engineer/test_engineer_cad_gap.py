# Responsibility: Verify the gap to the CAD (integration, 19 Dec: Opus got only the volume's off_pct): every build
#                 measures how far its boundary sits from the part's surface in mm - largest, 95th percentile, where -
#                 on a CFD mesh on its wall only; a gap past a quarter of the element size there is a "gap to CAD" bad
#                 spot drawn as a close-up (a cut on a flow mesh); the build's numbers, its facts file and the
#                 delivered quality records carry it.
# Boundaries: hand-built triangle surfaces (no gmsh, no mesher, no model), fake scenes and meshes, a bare session.
# Collaborates with: meshpipeline.engineer.cad_gap, meshpipeline.engineer.picture_set, meshpipeline.engineer.session,
#                    meshpipeline.engines.fea_engineer, meshpipeline.engines.cfd_engineer.
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import picture_set as PS
from meshpipeline.engineer.session import EngineerSession


def _plate_scene():
    """A 100 x 50 mm plate's top face F1 given as a triangle input (its own two triangles are the reference)."""
    X = np.array([[0.0, 0, 0], [100, 0, 0], [0, 50, 0], [100, 50, 0]])
    T = np.array([[0, 1, 2], [1, 3, 2]])

    def nearest(p):
        return {"face": "F1", "point_mm": list(p)}
    return SimpleNamespace(X=X, T=T, F=np.array([1, 1]), facts={"loaded": {"surface": True}}, diag=111.8,
                           box=[0.0, 0.0, 0.0, 100.0, 50.0, 5.0], nearest=nearest, path="")


def _grid(n: int, h: float, lift=None, z: float = 0.0):
    """An n x n grid of h mm squares on the plane z, each split in two; `lift(x, y)` -> z moves nodes off it."""
    xs = np.arange(n + 1) * h
    X = np.array([[x, y, z + (lift(x, y) if lift else 0.0)] for y in xs for x in xs])
    T = []
    for j in range(n):
        for i in range(n):
            a = j * (n + 1) + i
            T += [[a, a + 1, a + n + 1], [a + 1, a + n + 2, a + n + 1]]
    return X, np.array(T)


def _mesh(X, T, F=None, facts=None):
    return SimpleNamespace(MX=X, MT=T, MF=np.zeros(len(T), dtype=np.int64) if F is None else F, facts=facts or {})


def test_a_boundary_on_the_cad_has_no_gap_and_no_spot():
    X, T = _grid(20, 1.0)
    gap = GAP.measure(_plate_scene(), _mesh(X, T))
    assert gap["max_mm"] < 1e-9 and gap["p95_mm"] < 1e-9 and gap["spots"] == [] and gap["over_bar_pct"] == 0.0
    assert gap["against"] == "the input's own triangle surface"


def test_a_boundary_off_the_cad_is_measured_in_mm_and_is_a_spot_where_it_is():
    # the nodes over x, y in 5-8 mm stand 0.6 mm off the plate: past a quarter of the 1.1 mm elements there
    X, T = _grid(20, 1.0, lift=lambda x, y: 0.6 if 5 <= x <= 8 and 5 <= y <= 8 else 0.0)
    gap = GAP.measure(_plate_scene(), _mesh(X, T))
    assert abs(gap["max_mm"] - 0.6) < 1e-9 and gap["max_face"] == "F1"
    assert 5 <= gap["max_at_mm"][0] <= 8 and 5 <= gap["max_at_mm"][1] <= 8
    assert gap["p95_mm"] <= gap["max_mm"] and gap["over_bar_pct"] > 0
    assert len(gap["spots"]) == 1                                  # one place: one close-up, not one per triangle
    spot = gap["spots"][0]
    assert spot["face"] == "F1" and spot["gap_mm"] == 0.6 and spot["bar_mm"] < 0.6
    assert spot["radius_mm"] >= GAP.SPOT_ELEMENTS * spot["element_mm"] * 0.99
    # a gap under the bar (0.1 mm on 1.1 mm elements) is measured but is no spot
    X, T = _grid(20, 1.0, lift=lambda x, y: 0.1 if 5 <= x <= 8 and 5 <= y <= 8 else 0.0)
    low = GAP.measure(_plate_scene(), _mesh(X, T))
    assert abs(low["max_mm"] - 0.1) < 1e-9 and low["spots"] == []
    # ...unless the user's tolerance is tighter: "within 0.05 mm of the CAD" is the bar everywhere
    tight = GAP.measure(_plate_scene(), _mesh(X, T), (0.05, "A3"))
    assert len(tight["spots"]) == 1 and tight["spots"][0]["bar_mm"] == 0.05 and "line A3" in tight["bar"]
    # and a looser one wins over the share: 0.6 mm off is within "1 mm of the CAD"
    X, T = _grid(20, 1.0, lift=lambda x, y: 0.6 if 5 <= x <= 8 and 5 <= y <= 8 else 0.0)
    assert GAP.measure(_plate_scene(), _mesh(X, T), (1.0, "A3"))["spots"] == []


def test_a_gap_is_what_is_past_the_cad_drawings_own_error(monkeypatch):
    # a mesh 0.05 mm off a drawing that may itself be 0.06 mm off the CAD: no gap is known, whatever the tolerance
    scene = _plate_scene()
    monkeypatch.setattr(GAP, "reference", lambda _s: GAP.Cad(scene.X, scene.T, "the CAD", off=np.array([0.06, 0.06])))
    X, T = _grid(20, 1.0, z=0.05)
    gap = GAP.measure(scene, _mesh(X, T), (0.01, "A3"))
    assert gap["max_mm"] == gap["p95_mm"] == gap["over_bar_pct"] == 0.0 and gap["spots"] == []
    assert gap["known_to_mm"] == 0.06
    # past it the rest is
    X, T = _grid(20, 1.0, z=0.1)
    gap = GAP.measure(scene, _mesh(X, T), (0.01, "A3"))
    assert abs(gap["max_mm"] - 0.04) < 1e-9 and gap["over_bar_pct"] == 100.0 and len(gap["spots"]) == 1


def test_one_place_off_the_cad_is_one_spot_whatever_order_the_mesh_lists_it_and_two_places_are_two():
    # 19 Dec: on the VM's numpy the lifted patch came out as two spots (equal gaps tie, and the first pick fell on
    # its edge). Touching past-bar triangles are one area, one spot, covering all of it, in any triangle order.
    lifted = lambda x, y: 0.6 if 5 <= x <= 8 and 5 <= y <= 8 else 0.0     # noqa: E731
    X, T = _grid(20, 1.0, lift=lifted)
    for seed in range(6):
        order = np.random.default_rng(seed).permutation(len(T))
        spots = GAP.measure(_plate_scene(), _mesh(X, T[order]))["spots"]
        assert len(spots) == 1
        s = spots[0]
        corners = np.array([[x, y, 0.6] for x in (5.0, 8.0) for y in (5.0, 8.0)])
        assert (np.linalg.norm(corners - np.asarray(s["at_mm"]), axis=1) <= s["radius_mm"]).all()
    # two lifted patches that do not touch are two places, two spots
    X, T = _grid(20, 1.0, lift=lambda x, y: 0.6 if (2 <= x <= 4 or 14 <= x <= 16) and 2 <= y <= 4 else 0.0)
    spots = GAP.measure(_plate_scene(), _mesh(X, T))["spots"]
    assert len(spots) == 2 and {s["at_mm"][0] < 10 for s in spots} == {True, False}


def test_a_checklist_line_on_the_gap_is_measured_and_its_bar_is_the_users_tolerance():
    from meshpipeline.engineer import acceptance as ACC
    line = {"id": "A3", "says": "within 0.1 mm of the CAD", "kind": "asked",
            "measure": {"what": "gap_to_cad", "stat": "max"}, "at_most": 0.1}
    assert "gap_to_cad" in ACC.MEASURES
    mesh = SimpleNamespace(facts={"gap_to_cad": {"max_mm": 0.18, "p95_mm": 0.06}})
    assert ACC.measure(line, mesh, "gmsh") == 0.18 and ACC.within(line, 0.18) is False
    assert ACC.measure({**line, "measure": {"what": "gap_to_cad", "stat": "p95"}}, mesh, "gmsh") == 0.06
    assert ACC.gap_tolerance([{"id": "A1", "measure": {"what": "growth"}, "at_most": 1.8}, line]) == (0.1, "A3")
    tol, lid = ACC.gap_tolerance([{**line, "at_most": None, "target": 0.2, "tolerance_pct": 50}])
    assert abs(tol - 0.3) < 1e-12 and lid == "A3"
    assert ACC.gap_tolerance([{**line, "measure": {"what": "gap_to_cad", "stat": "p95"}}]) is None   # not the largest
    assert ACC.gap_tolerance([]) is None


def test_a_flat_element_over_a_curve_sags_by_its_chord_and_stays_under_the_bar():
    # a 5 mm radius tube: the reference at 1 degree a side, the mesh an octagon - its sag is R(1 - cos(22.5 deg))
    def tube(n, length=8.0, rows=2):
        X, T = [], []
        for k in range(rows + 1):
            for i in range(n):
                a = 2 * math.pi * i / n
                X.append([5 * math.cos(a), 5 * math.sin(a), length * k / rows])
        for k in range(rows):
            for i in range(n):
                a, b = k * n + i, k * n + (i + 1) % n
                T += [[a, b, a + n], [b, b + n, a + n]]
        return np.array(X), np.array(T)
    RX, RT = tube(360, rows=8)
    scene = SimpleNamespace(X=RX, T=RT, facts={"loaded": {"surface": True}}, diag=13.0, box=[-5, -5, 0, 5, 5, 8],
                            nearest=lambda p: {"face": "F3"}, path="")
    X, T = tube(8)
    gap = GAP.measure(scene, _mesh(X, T))
    assert abs(gap["max_mm"] - 5 * (1 - math.cos(math.pi / 8))) < 0.01
    assert gap["spots"] == []                      # the sag is a tenth of an element: a curve, not a bad spot


def test_a_flow_mesh_is_measured_on_its_wall_only():
    wall_X, wall_T = _grid(10, 2.0)
    top_X, top_T = _grid(10, 2.0, z=1.0)            # the top of the layers, 1 mm over the wall
    box_X, box_T = _grid(2, 300.0, z=500.0)         # a side of the far-field box
    X = np.vstack([wall_X, top_X, box_X])
    T = np.vstack([wall_T, top_T + len(wall_X), box_T + len(wall_X) + len(top_X)])
    F = np.r_[np.full(len(wall_T), 7), np.full(len(top_T), 8), np.full(len(box_T), 9)]
    tagged = GAP.measure(_plate_scene(), _mesh(X, T, F, {"cfd": {}, "wall_surface_tags": [7]}))
    assert tagged["max_mm"] < 1e-9 and tagged["triangles_measured"] == len(wall_T)
    # a flow mesh with no wall tags (hex core keeps only its wall): the far-field box is still left out by the box
    no_tags = GAP.measure(_plate_scene(), _mesh(np.vstack([wall_X, box_X]), np.vstack([wall_T, box_T + len(wall_X)]),
                                               facts={"cfd": {}}))
    assert no_tags["max_mm"] < 1e-9 and no_tags["triangles_measured"] == len(wall_T)


def test_a_gap_past_its_bar_is_a_bad_spot_seen_as_a_close_up_or_a_cut():
    scene = _plate_scene()
    gap = {"max_mm": 0.6, "spots": [{"at_mm": [6.0, 6.0, 0.6], "radius_mm": 6.8, "gap_mm": 0.6, "element_mm": 1.14,
                                     "bar_mm": 0.285, "face": "F1"}]}
    fea = PS.spots(scene, SimpleNamespace(facts={"gap_to_cad": gap}), [], {}, fea=True)
    spot = next(s for s in fea if s["kind"] == PS.GAP_KIND)
    assert "0.6 mm off the CAD surface at F1" in spot["why"] and "the bar is 0.285 mm" in spot["why"]
    assert spot["label"] == ["F1"] and "cut" not in spot
    views, unknown = PS.resolve(scene, SimpleNamespace(facts={}), [spot["id"]], fea, None)
    assert not unknown and views[0]["kind"] == PS.GAP_KIND and views[0]["radius_mm"] == 6.8     # a close-up
    flow = PS.spots(scene, SimpleNamespace(facts={"gap_to_cad": gap, "cfd": {}}), [], {}, fea=False)
    spot = next(s for s in flow if s["kind"] == PS.GAP_KIND)
    views, _u = PS.resolve(scene, SimpleNamespace(facts={}), [spot["id"]], flow, None)
    assert views[0]["kind"] == "cut" and views[0]["cut"]["radius_mm"] == 6.8                  # the CAD line on a cut


def test_the_build_keeps_the_gap_in_its_facts_and_its_numbers(tmp_path):
    X, T = _grid(20, 1.0, lift=lambda x, y: 0.6 if 5 <= x <= 8 and 5 <= y <= 8 else 0.0)
    facts_path = tmp_path / "mesh_facts.json"
    facts_path.write_text(json.dumps({"elements": 10}))
    mesh = SimpleNamespace(MX=X, MT=T, MF=np.zeros(len(T), dtype=np.int64), facts={"elements": 10}, path=facts_path,
                           summary=lambda: {"size_everywhere_mm": {"median": 1.1}})
    s = EngineerSession.__new__(EngineerSession)
    s._ensure_scene = _plate_scene
    s._shape_vs_cad(mesh)
    assert json.loads(facts_path.read_text())["gap_to_cad"]["max_mm"] == 0.6      # every later read of the build has it
    n = EngineerSession._numbers(s, mesh)
    assert n["gap_to_cad"]["max_mm"] == 0.6 and n["gap_to_cad"]["max_face"] == "F1"
    assert "spots" not in n["gap_to_cad"] and n["gap_to_cad"]["spots_past_bar"] == 1
    # a part with no surface to measure against: no number, never a stop
    s._ensure_scene = lambda: SimpleNamespace(X=np.zeros((0, 3)), T=np.zeros((0, 3), dtype=np.int64),
                                              facts={"loaded": {"surface": True}}, diag=1.0, path="")
    bare = SimpleNamespace(**{**vars(mesh), "facts": {}})
    s._shape_vs_cad(bare)
    assert "gap_to_cad" not in bare.facts


def test_the_delivered_quality_records_carry_the_gap(tmp_path):
    from meshpipeline.engines.cfd_engineer import MARK_KEY, deliver_case
    from meshpipeline.engines.fea_engineer import panel_numbers
    gap = {"max_mm": 0.6, "p95_mm": 0.1, "max_at_mm": [6, 6, 0.6], "max_face": "F1", "over_bar_pct": 0.8,
           "bar": "0.25 of the element size there", "against": "the CAD surface (its fine tessellation)"}
    panel = panel_numbers({"numbers": {"gap_to_cad": {**gap, "spots_past_bar": 1, "median_mm": 0.0}}})
    assert panel["gap_to_cad"] == gap                                  # FEA: quality.json's engineer panel and top
    case, ws = tmp_path / "case", tmp_path / "ws"
    case.mkdir()
    ws.mkdir()
    (case / "mesh_quality.json").write_text(json.dumps({"max_non_ortho": 40}))
    deliver_case(ws, case, build={"numbers": {"gap_to_cad": gap}}, report="r", floor={}, delivered="b2")
    q = json.loads((ws / "mesh_quality.json").read_text())
    assert q["gap_to_cad"] == gap and q[MARK_KEY]["numbers"]["gap_to_cad"] == gap and q["max_non_ortho"] == 40


def test_the_distance_is_to_the_surface_beside_a_long_strip_whatever_the_triangles_round_it():
    """A CAD kernel's flat face is a few long triangles beside a curve's many tiny ones: a point on the long one is on
    the surface, though every centre near it is a tiny one's (22 Dec: a heat sink read 9.3 mm off for 0.13)."""
    import numpy as np

    from meshpipeline.engineer.cad_gap import distances
    long = np.array([[[0, 0, 0], [100, 0, 0], [100, 1, 0]], [[0, 0, 0], [100, 1, 0], [0, 1, 0]]], float)
    at = np.linspace(0, 1, 40)
    tiny = np.array([[[5 + x, 0.5, 3], [5 + x + 0.01, 0.5, 3], [5 + x, 0.51, 3]] for x in at])
    pts = np.array([[5.5, 0.5, 0], [5.5, 0.5, 0.25], [5.5, 0.5, 0], [101, 0.5, 0]], float)
    assert np.allclose(distances(pts, np.concatenate([long, tiny])), [0, 0.25, 0, 1], atol=1e-9)


def test_the_fine_copy_of_the_cad_holds_a_tiny_round_on_a_long_part(tmp_path):
    """The fine tessellation is the kernel's, so a small hole in a long plate costs seconds and is still followed."""
    import time

    import numpy as np
    import pytest
    gmsh = pytest.importorskip("gmsh")
    pytest.importorskip("OCP")
    from meshpipeline.engineer.routes import gmsh_fea
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    plate = gmsh.model.occ.addBox(0, 0, 0, 1000, 50, 5)
    hole = gmsh.model.occ.addCylinder(20, 25, -1, 0, 0, 7, 0.5)
    gmsh.model.occ.cut([(3, plate)], [(3, hole)])
    gmsh.model.occ.synchronize()
    gmsh.write(str(tmp_path / "p.step"))
    gmsh.finalize()
    t = time.monotonic()
    gmsh_fea._fine({"cad": str(tmp_path / "p.step"), "out": str(tmp_path)})
    assert time.monotonic() - t < 30
    got = np.load(tmp_path / "cad_fine.npz")
    X = got[got.files[0]]
    r = np.hypot(X[:, 0] - 20, X[:, 1] - 25)
    round_ = r < 0.6
    assert round_.sum() >= 2 * 60 and np.abs(r[round_] - 0.5).max() < 1e-6
    assert not (tmp_path / "cad_fine.brep").exists()


def test_a_face_the_kernel_cannot_draw_is_left_out_alone(tmp_path, monkeypatch):
    # (22 Dec: two slivers of 0.1 mm2 took the whole fine drawing from a part of 1.5 m, and a sound mesh was called off)
    import pytest
    gmsh = pytest.importorskip("gmsh")
    pytest.importorskip("OCP")
    from meshpipeline.engineer.routes import gmsh_fea
    from meshpipeline.engines import true_drawing as TD
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    box = gmsh.model.occ.addBox(0, 0, 0, 100, 60, 8)
    gmsh.model.occ.synchronize()
    gmsh.model.occ.chamfer([box], [3], [1], [0.3])
    gmsh.model.occ.synchronize()
    gmsh.write(str(tmp_path / "p.step"))
    gmsh.finalize()
    whole, small = TD.of_face, 0.3 * 2 ** 0.5 * 100

    def of_face(face, sag):
        got = whole(face, sag)
        P, T, _off = got
        area = 0.5 * np.linalg.norm(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), axis=1).sum()
        return None if area < small else got
    monkeypatch.setattr(TD, "of_face", of_face)
    gmsh_fea._fine({"cad": str(tmp_path / "p.step"), "out": str(tmp_path)})
    a = np.load(tmp_path / "cad_fine.npz")
    left = len(a["undrawn"])
    assert left == 1 and 0.0 < a["undrawn"][0] < small and len(np.unique(a["face"])) == 6
    # what is not known is how far the chamfer reaches, and only for what stands beside it
    far = a["off"][a["off"] > 0]
    assert 0 < len(far) < len(a["T"]) and 0.05 < far.max() < 0.43
    cad = GAP._with_solids(a, [{"id": "P1", "box_mm": [0, 0, 0, 100, 60, 8], "centre_mm": a["solids"][0][3:6].tolist(),
                                "volume_mm3": a["solids"][0][0]}])
    assert "1 face(s)" in cad.what and "P1" in cad.parts
    # what the faces enclose is short of the one left out: the kernel's own volume, known as well as the two agree
    stated, held = (float(v) for v in a["solids"][0][:2])
    assert abs(stated - held) > 1.0 and cad.volumes["P1"][0] == stated
    assert abs(cad.volumes["P1"][1] - abs(stated - held) / stated * 100.0) < 1e-9


def test_what_a_coarse_drawing_leaves_of_a_small_part_is_put_back():
    # a rod drawn with 24 sides: its flat sides enclose 1.1% less than the rod does, and a mesh on the rod is not that much too big
    n, r, long = 24, 5.0, 40.0
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ring = np.stack([r * np.cos(t), r * np.sin(t)], axis=1)
    rim = [np.column_stack([ring, np.full(n, z)]) for z in (0.0, long)]
    j = np.arange(n)
    k = (j + 1) % n
    side = np.vstack([np.stack([j, k, k + n], 1), np.stack([j, k + n, j + n], 1)])
    fan = np.stack([np.zeros(n - 2, int), np.arange(1, n - 1), np.arange(2, n)], 1)
    X = np.vstack([*rim, *rim])                                     # (each face has nodes of its own)
    T = np.vstack([side, fan[:, ::-1] + 2 * n, fan + 3 * n])
    real = np.pi * r * r * long
    a = {"X": X, "T": T, "face": np.repeat([1, 2, 3], [2 * n, n - 2, n - 2]), "off": np.full(len(T), 0.05),
         "undrawn": np.zeros(0), "sides": np.array([(0, 1, 1), (0, 2, 1), (0, 3, 1)]),
         "solids": np.array([[real, *GAP.SHAPE.surface_volume(X, T), 0.0, 0.0, long / 2]])}
    cad = GAP._with_solids(a, [{"id": "P1", "box_mm": [-r, -r, 0, r, r, long], "centre_mm": [0, 0, long / 2], "volume_mm3": real}])
    whole, known = cad.volumes["P1"]
    assert abs(whole / real - 1) < 2e-4
    assert 0.010 < cad.left["P1"] / real < 0.0125 and known < 0.35


def test_the_scene_made_elsewhere_takes_the_cad_this_run_holds(tmp_path):
    # the part was read ahead by another process: the job names the CAD where that one had it (a fan, 22 Dec: no fine
    # copy was made, and 0.89 mm was said against a coarse one where 0.074 mm was real)
    sdir = tmp_path / "scene"
    sdir.mkdir()
    cad = tmp_path / "part.step"
    cad.write_text("x")
    job = sdir / "job.json"
    job.write_text(json.dumps({"cad": "/gone/part.step", "unit_to_mm": 1.0}))
    opened: list = []

    class Route:
        def __init__(self, path):
            self.path = path

        @property
        def cad(self):
            opened.append(self.path)
            return str(self.path)
    mine, scene = Route(cad), sdir / "scene.json"
    GAP.at_hand(scene, mine)
    assert opened == [], "a turn that measures nothing opens no part"
    GAP._file_here(scene)
    assert json.loads(job.read_text()) == {"cad": str(cad), "unit_to_mm": 1.0}
    # a CAD that is there is left as named; a run with no file of its own changes nothing
    other = tmp_path / "other.step"
    other.write_text("y")
    theirs = Route(other)
    GAP.at_hand(scene, theirs)
    GAP._file_here(scene)
    assert json.loads(job.read_text())["cad"] == str(cad) and opened == [cad]
    job.write_text(json.dumps({"cad": "/gone/part.step"}))
    nowhere = Route("/nowhere/part.step")
    GAP.at_hand(scene, nowhere)
    GAP._file_here(scene)
    GAP.at_hand(tmp_path / "none" / "scene.json", mine)
    GAP._file_here(tmp_path / "none" / "scene.json")
    assert json.loads(job.read_text())["cad"] == "/gone/part.step"


def test_a_part_with_no_elements_is_the_first_thing_told_and_counts_in_the_volume():
    from meshpipeline.engines import cad_fidelity as FID
    parts = [{"id": f"P{k}", "volume_mm3": v, "centre_mm": [k, 0, 0]} for k, v in ((1, 1000.0), (2, 50.0), (3, 9000.0))]
    scene, mesh = SimpleNamespace(facts={"parts": parts}), SimpleNamespace(facts={"volume": {"by_part_mm3": {"P1": 1000.0}}})
    gone = GAP._gone(scene, mesh)
    assert [g["part"] for g in gone] == ["P3", "P2"] and gone[0]["at_mm"] == [3, 0, 0]
    mesh.facts["volume"] = {}
    assert GAP._gone(scene, mesh) == []                 # (the mesh's own volume was not read: nothing is told)
    vol = {"parts": [{"part": "P3", "off_pct": -100.0, "size_explains_pct": 0.0, "beyond_size_pct": -100.0, "beyond_bar_pct": 0.1}]}
    got = GAP.faults({"gone": gone, "missed": [{"part": "P3", "gap_mm": 1.0, "element_mm": 2.0, "at_mm": [3, 1, 0]},
                                               {"part": "P1", "gap_mm": 1.0, "element_mm": 2.0, "at_mm": [1, 1, 0]}]}, vol)
    assert [(f["what"], f["part"]) for f in got] == [(GAP.GONE, "P3"), (GAP.GONE, "P2"), (GAP.MISSING, "P1")]
    miss = GAP.fault_miss(got[0])
    assert miss["short"] == 1.0 and miss["where"]["part"] == "P3"
    said = FID._solid_words({"faults": got, "beyond_size": -0.9, "beyond_bar": 0.001}, "The mesh's volume is 90.0% smaller than your CAD's")
    assert said.startswith("P3, P2 are not in the mesh: no elements were made there. The mesh's volume is 90.0% smaller")


def _with_a_tab(gap: float):
    """A block 10 x 10 x 4 with a tab 4 x 4 x 2 standing `gap` off its top, one part: the block's top and the tab's underside
    are two faces (6, 12), each drawn whole."""
    def box(lo, hi, first):
        x0, y0, z0, x1, y1, z1 = *lo, *hi
        X = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float)
        quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
        return X, [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))], [first + k for k in range(6) for _ in (0, 1)]
    A, Ta, Fa = box((0, 0, 0), (10, 10, 4), 1)
    B, Tb, Fb = box((3, 3, 4 + gap), (7, 7, 6 + gap), 7)
    T = np.array([*Ta, *(tuple(i + 8 for i in t) for t in Tb)])
    return GAP.Cad(np.vstack([A, B]), T, "drawn", face=np.array([*Fa, *Fb]), parts={"P1": (T, np.arange(len(T)))})


@pytest.mark.parametrize("gap,missing,joined", [(0.0, [], [2, 7]), (1.0, [2, 7], [])])
def test_two_faces_of_one_part_that_lie_on_each_other_are_not_a_missing_piece(gap, missing, joined):
    """A mesh right to 0.007% of the part's volume was refused with "a piece of the part is missing": two faces of the part lay on
    each other and the mesh was joined through them. With room between them the same mesh does miss them."""
    cad = _with_a_tab(gap)
    # the mesh: the part's outside, small elements, without the two faces under the tab
    inside = lambda P: (P[:, :2] > 3 - 1e-9).all(axis=1) & (P[:, :2] < 7 + 1e-9).all(axis=1)      # noqa: E731
    tris, face = [], []
    for t, f in zip(cad.X[cad.T], cad.face, strict=True):
        n = 40
        for i in range(n):
            for j in range(n - i):
                p = lambda a, b, t=t: t[0] + (t[1] - t[0]) * a / n + (t[2] - t[0]) * b / n      # noqa: E731
                tris.append([p(i, j), p(i + 1, j), p(i, j + 1)])
                face.append(f)
                if i + j < n - 1:
                    tris.append([p(i + 1, j), p(i + 1, j + 1), p(i, j + 1)])
                    face.append(f)
    tris, face = np.array(tris), np.array(face)
    keep = (face != 7) & ~((face == 2) & inside(tris.mean(axis=1)))
    tris, face = tris[keep], face[keep]
    wall = GAP._Wall(tris, GAP.SHAPE.midpoints(tris), np.arange(3 * len(tris)).reshape(-1, 3), face)
    faces = [{"id": f"F{k}", "tag": k, "parts": ["P1"]} for k in range(1, 13)]
    scene = SimpleNamespace(facts={"faces": faces}, nearest=lambda p: {})
    out, on_itself = GAP._missed(scene, cad, wall, {"P1": np.arange(len(tris))}, 0.25)
    on = lambda rows: sorted({2 if abs(r["at_mm"][2] - 4.0) < 1e-6 and gap else 7 if gap else 0 for r in rows})      # noqa: E731
    assert (len(out), len(on_itself)) == (len(missing), len(joined))
    assert not gap or on(out) == missing
    assert all(r["at_mm"][2] == 4.0 and 3 <= r["at_mm"][0] <= 7 for r in on_itself)


def test_a_small_face_is_matched_by_its_own_size_and_not_the_whole_parts():
    # (an aircraft, 22 Dec: F190 of 62.2 mm2 was held to F102, 61.7 mm2 and 18 mm away, and read 11.9 mm off its place)
    def square(x, y, z, a):
        return np.array([[x, y, z], [x + a, y, z], [x + a, y + a, z], [x, y + a, z]], float)
    wide, near, far = square(0, 0, 0, 3000.0), square(2700, 1500, 5, 8.0), square(2718, 1500, 5, 7.9)
    foil = square(2700, 100, 5, 10.0), square(2700, 100, 5.2, 10.0)
    X = np.vstack([wide, near, far, *foil])
    T = np.array([[4 * k + i for i in t] for k in range(5) for t in ((0, 1, 2), (0, 2, 3))])
    face = np.repeat([1, 2, 3, 4, 5], 2)
    cad = GAP.Cad(X, T, "drawn", face=face, parts={"P1": ("", np.arange(len(T)))})
    faces = [{"tag": 2, "area_mm2": 63.2, "centre_mm": [2704, 1504, 5]}, {"tag": 3, "area_mm2": 63.2, "centre_mm": [2722, 1504, 5]},
             {"tag": 4, "area_mm2": 100.0, "centre_mm": [2705, 105, 5.2]}, {"tag": 5, "area_mm2": 100.0, "centre_mm": [2705, 105, 5]}]
    got = cad.sides_of("P1", faces)
    first = min(got.values())
    assert {t: s - first for t, s in got.items()} == {2: 0, 3: 1, 4: 2, 5: 3}


def test_a_mesh_that_could_not_be_measured_says_so_on_the_build_and_at_the_delivery(tmp_path, monkeypatch):
    """Whether or not the user asked for a tolerance: nobody knows how far that mesh is from the part."""
    facts_path = tmp_path / "mesh_facts.json"
    facts_path.write_text(json.dumps({"elements": 10}))
    mesh = SimpleNamespace(facts={"elements": 10}, path=facts_path, summary=lambda: {})
    s = EngineerSession.__new__(EngineerSession)
    s.s, s.t = {"builds": {}}, {"lines": []}
    s._ensure_scene = _plate_scene

    def fails(*_a):
        raise MemoryError
    monkeypatch.setattr(GAP, "read_build", fails)
    s._shape_vs_cad(mesh)
    assert json.loads(facts_path.read_text())["gap_to_cad_not_measured"] == "the measuring ran out of memory"
    s.s["builds"]["b1"] = {"numbers": s._numbers(mesh)}
    said = "The gap to the CAD could not be measured: the measuring ran out of memory"
    assert [r["what"] for r in s._not_met("b1")["rows"]] == [said]
    assert s.unmet_of("b1") == {"asks": {"total": 0, "missed": 0}, "lines": [said], "broken": 1} and s._miss_lines("b1") == [said + "."]


def test_a_measure_whose_process_died_is_told_and_never_made_again_in_the_run(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import base
    (tmp_path / "scene.json").write_text("{}")
    mesh = SimpleNamespace(MT=np.zeros((GAP.OWN_PROCESS_TRIANGLES, 3)), path=tmp_path / "mesh_facts.json")
    monkeypatch.setattr(GAP, "against_cad", lambda *a: pytest.fail("made again inside the run's own process"))
    for ended, why in (((-9, 3.0, ""), "ran out of memory"), ((1, 3.0, "Traceback\nMemoryError: a worker was killed"), "ran out of memory"),
                       ((base.STALLED, 1200.0, ""), "no progress"), ((1, 3.0, "ValueError: no wall"), "ValueError: no wall"),
                       ((0, 3.0, ""), "without a result")):
        monkeypatch.setattr(base, "run_child", lambda *a, _ended=ended, **k: _ended)
        with pytest.raises(GAP.NotMeasured, match=why):
            GAP.read_build(SimpleNamespace(path=str(tmp_path / "scene.json")), mesh)
