# Responsibility: Verify FEA ASSEMBLIES end to end on small parts of known geometry: which parts touch or pass into each other (cad/fea_assembly), how they are staged for each connection, and the REAL FEA driver meshing them - bonded as one conformal mesh with shared nodes, contact as separate meshes with named contact pairs - with every part its own set and every face of every part named in each solver file.
# Boundaries: parts are built in the test (tests/fea_fixtures.py) and meshed in-process by the real driver; no solver runs here (tests/unit/engines/test_fea_textbook.py solves the textbook assembly cases in CalculiX).
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")
pytest.importorskip("vtkmodules.vtkFiltersCore")

from tests import fea_fixtures as fx  # noqa: E402

from meshpipeline.cad import fea_assembly as A  # noqa: E402
from meshpipeline.engines import fea_driver as FD  # noqa: E402

# #
# what the assembly is
# #

def test_touching_parts_share_a_face_and_overlapping_parts_a_piece():
    rec = A.record(fx.touching_blocks(), mm_per_unit=1.0)
    assert [p["id"] for p in rec["parts"]] == ["Part_1", "Part_2"]
    (itf,) = rec["interfaces"]
    assert itf["kind"] == "touching" and itf["parts"] == ["Part_1", "Part_2"]
    assert itf["area_mm2"] == pytest.approx(100.0, rel=1e-6)
    assert itf["at_mm"] == pytest.approx([10.0, 5.0, 5.0], abs=1e-6)
    assert len(itf["faces"]["Part_1"]) == 1 and len(itf["faces"]["Part_2"]) == 1
    assert rec["free_parts"] == [] and rec["fused"]

    over = A.record(fx.overlapping_blocks(), mm_per_unit=1.0)
    (itf,) = over["interfaces"]
    assert itf["kind"] == "overlap" and itf["overlap_share"] == pytest.approx(0.2, rel=1e-6)
    assert any("pass into each other" in n for n in over["notes"])

    apart = A.record(fx.two_blocks(), mm_per_unit=1.0)
    assert apart["interfaces"] == [] and apart["free_parts"] == ["Part_1", "Part_2"]


def test_every_face_is_named_by_its_part_and_its_place_in_it():
    shape = fx.touching_blocks()
    names = A.global_face_names(shape)
    assert names == [f"Part_1_Face_{j}" for j in range(1, 7)] + [f"Part_2_Face_{j}" for j in range(1, 7)]
    rec = {"faces": {"Face_1": {}, "Face_7": {}}, "hot_spots": [{"faces": ["Face_8"]}],
           "thickness": {"face": "Face_2"}}
    out = A.rename_record(rec, names)
    assert set(out["faces"]) == {"Part_1_Face_1", "Part_2_Face_1"}
    assert out["hot_spots"][0]["faces"] == ["Part_2_Face_2"] and out["thickness"]["face"] == "Part_1_Face_2"


@pytest.mark.parametrize("raw, said", [("SOLID", ""), ("Part1", ""), ("3", ""), ("=>[0:1:1:2]", ""),
                                       ("Open CASCADE STEP translator 7.9 1", ""), ("Valve body", "Valve body"),
                                       ("TornilloM3", "TornilloM3")])
def test_a_generic_body_name_is_no_name(raw, said):
    assert A.readable_body_name(raw) == said


def test_bonded_staging_shares_the_touching_face_and_contact_keeps_both(tmp_path):
    bonded = A.stage(fx.touching_blocks(), A.BONDED, tmp_path / "b")
    assert bonded["mode"] == A.PAIR_BONDED and len(bonded["volumes"]) == 2
    shared = [s for s in bonded["surfaces"] if len(s["names"]) == 2]
    assert len(shared) == 1 and len(bonded["surfaces"]) == 11
    assert bonded["pairs"][0]["kind"] == A.PAIR_BONDED
    contact = A.stage(fx.touching_blocks(), A.CONTACT, tmp_path / "c")
    assert contact["mode"] == A.PAIR_CONTACT and len(contact["surfaces"]) == 12
    (pair,) = contact["pairs"]
    assert pair["kind"] == A.PAIR_CONTACT and pair["faces"] == {"1": ["Part_1_Face_2"], "2": ["Part_2_Face_1"]}
    assert (tmp_path / "c" / A.STAGED).exists() and (tmp_path / "c" / A.SIDECAR).exists()


# #
# the real driver
# #



def test_the_connection_is_bonded_unless_the_user_said_contact():
    assert FD.connection_of({}) == "bonded"
    assert FD.connection_of({"fea_connection": "contact"}) == "contact"
    assert FD.connection_of({"fea_connection": "glued"}) == "bonded"


def test_the_ansys_contact_faces_point_out_of_their_element():
    from meshpipeline.engines.fea_assembly_deck import _oriented
    from meshpipeline.engines.gmsh.abaqus_deck import FaceSet

    corners = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
    # the four corners, then the middles of 1-2, 2-3, 3-1, 1-4, 2-4, 3-4 (a 10-node tet)
    ends = np.array([[0, 1], [1, 2], [2, 0], [0, 3], [1, 3], [2, 3]])
    xyz = np.concatenate([corners, corners[ends].mean(axis=1)])
    every = FaceSet("Face_1", 1, np.ones(4, np.int64), np.arange(1, 5), np.arange(1, 5))
    for conn in (np.arange(1, 5)[None], np.arange(1, 11)[None]):
        faces = _oriented(conn, every, lambda ids: xyz[np.asarray(ids) - 1])
        assert faces.shape == (4, 3 if conn.shape[1] == 4 else 6)
        assert len({tuple(sorted(f[:3])) for f in faces.tolist()}) == 4                  # each of the four faces once
        for f in faces:
            a, b, c = xyz[f[:3] - 1]
            (other,) = {1, 2, 3, 4} - set(f[:3].tolist())
            assert float(np.dot(np.cross(b - a, c - a), xyz[other - 1] - a)) < 0
            if len(f) == 6:                                                              # the middles of 1-2, 2-3, 3-1
                assert np.allclose(xyz[f[3:] - 1], 0.5 * np.stack([a + b, b + c, c + a]))


def test_the_stage_record_names_every_face_by_its_part_and_finds_the_joint(tmp_path):
    from meshpipeline.cad.fea_measure import measure_cad
    from meshpipeline.cad.scout import read_cad

    path = fx.write_step(fx.touching_blocks(), tmp_path / "blocks.step")
    shape = read_cad(path)
    out = A.measure_assembly(shape, measure_cad(shape, mm_per_unit=1.0), source=path, mm_per_unit=1.0)
    assert len(out["faces"]) == 12 and all(k.startswith("Part_") for k in out["faces"])
    assert out["face_names"] == "Part_k_Face_j"
    (itf,) = out[A.FACT_KEY]["interfaces"]
    assert itf["kind"] == "touching" and itf["area_mm2"] == pytest.approx(100.0, rel=1e-6)


def test_three_bodies_on_one_place_give_every_pair_its_interface():
    tripled = fx._compound(fx._box(0, 0, 0, 10, 10, 10), fx._box(0, 0, 0, 10, 10, 10), fx._box(0, 0, 0, 10, 10, 10))
    rec = A.record(tripled, mm_per_unit=1.0)
    assert sorted(tuple(i["parts"]) for i in rec["interfaces"]) == [
        ("Part_1", "Part_2"), ("Part_1", "Part_3"), ("Part_2", "Part_3")]
    assert rec["free_parts"] == []


def test_parts_meshed_apart_never_share_a_face_the_file_already_shared(tmp_path):
    shared = A.fuse(A.solids(fx.touching_blocks())).shape          # two solids sharing their face
    assert len(A.global_face_names(shared)) == 11
    side = A.stage(shared, A.CONTACT, tmp_path / "c")
    assert len(side["surfaces"]) == 12 and all(len(s["names"]) == 1 for s in side["surfaces"])
    (pair,) = side["pairs"]
    assert pair["faces"]["1"] and pair["faces"]["2"]


def test_a_part_wholly_inside_another_is_said_when_no_pair_can_join_them(tmp_path):
    # a 4 mm block strictly inside a 10 mm one: they meet only inside the big one's material
    inner = fx._compound(fx._box(0, 0, 0, 10, 10, 10), fx._box(3, 3, 3, 4, 4, 4))
    side = A.stage(inner, A.CONTACT, tmp_path / "c")
    assert side["pairs"] == [] and side["unpaired"] == [{"inner": "Part_2", "outer": "Part_1"}]
    assert any("Part_2 lies wholly inside Part_1" in n and "not joined by a contact pair" in n
               for n in side["notes"])


def _cube_surface(cubes):
    """A labelled triangle surface (mm) of axis-aligned cubes, outward facing, faces Part_k_Face_j."""
    from meshpipeline.cad.fea_features import Surface

    quads = [((0, 2, 3, 1), 0), ((4, 5, 7, 6), 0), ((0, 1, 5, 4), 0), ((2, 6, 7, 3), 0), ((0, 4, 6, 2), 0),
             ((1, 3, 7, 5), 0)]
    xyz, tris, label, names = [], [], [], []
    for k, (x, y, z, d) in enumerate(cubes, start=1):
        base = len(xyz)
        xyz += [(x + d * i, y + d * j, z + d * m) for i in (0, 1) for j in (0, 1) for m in (0, 1)]
        for j, ((q0, q1, q2, q3), _u) in enumerate(quads, start=1):
            names.append(f"Part_{k}_Face_{j}")
            tris += [(base + q0, base + q2, base + q1), (base + q0, base + q3, base + q2)]
            label += [len(names) - 1] * 2
    return Surface(np.asarray(xyz, float), np.asarray(tris), np.asarray(label), names)


def test_the_estimate_holds_a_parts_base_at_its_centre():
    from meshpipeline.engines.fea_size_field import SizeField

    surf = _cube_surface([(0, 0, 0, 100), (100, 0, 0, 10)])
    signed = SizeField(surf, [], growth=1.3).signed(np.array([[50.0e-3, 50e-3, 50e-3]]))
    assert signed[0] < 0                                                    # the cubes face outward
    faces = [f"Part_2_Face_{j}" for j in range(1, 7)]
    zone = {"id": "P2", "kind": "part", "faces": faces, "size_m": 1.0e-3, "reach_m": 0.0, "part": "Part_2"}
    field = SizeField(surf, [zone], growth=1.3)
    h = field.sizes(np.array([[105e-3, 5e-3, 5e-3], [130e-3, 5e-3, 5e-3]]))[0]
    assert h[0] == pytest.approx(1.0e-3)                                   # the centre: the part's own size
    assert h[1] == pytest.approx(1.0e-3 + 0.3 * 20e-3)                     # outside: grows from its faces


def test_overlapping_parts_tied_are_said_to_count_the_shared_piece_twice(tmp_path):
    side = A.stage(fx.overlapping_blocks(), A.BONDED, tmp_path / "t", tie=True)
    assert side["mode"] == "tie"
    assert any("counted in both parts" in n for n in side["notes"])
    assert not any("ADJUST" in n for n in side["notes"])


def test_the_pruned_size_field_equals_measuring_every_zone_everywhere():
    """sizes() skips a zone where its box proves it cannot be finer: the answer must be the one measuring
    every zone at every point gives."""
    from meshpipeline.engines.fea_size_field import SizeField

    surf = _cube_surface([(0, 0, 0, 40), (40, 0, 0, 10), (0, 40, 0, 20)])
    zones = [{"id": f"F{k}", "kind": "hole", "faces": [f], "size_m": s, "reach_m": 0.5e-3}
             for k, (f, s) in enumerate([("Part_1_Face_2", 0.4e-3), ("Part_2_Face_3", 0.8e-3),
                                         ("Part_3_Face_1", 0.5e-3), ("Part_1_Face_5", 2e-3)])]
    zones += [{"id": f"P{k}", "kind": "part", "faces": [f"Part_{k}_Face_{j}" for j in range(1, 7)],
               "size_m": s, "reach_m": 0.0, "part": f"Part_{k}"} for k, s in ((1, 6.9e-3), (2, 1.7e-3), (3, 3.5e-3))]
    field = SizeField(surf, zones, growth=1.3)
    rng = np.random.default_rng(0)
    pts = rng.uniform([-5e-3, -5e-3, -5e-3], [55e-3, 65e-3, 45e-3], size=(4000, 3))
    got = field.sizes(pts)[0]
    want = np.full(len(pts), np.inf)
    for g in field.groups:
        if g.inside:
            continue
        d = np.abs(g.faces(pts))
        want = np.minimum(want, g.size + 0.3 * np.maximum(0.0, d - g.reach))
    inside = [g for g in field.groups if g.inside]
    for g in inside:
        box = np.linalg.norm(np.maximum(0.0, np.maximum(g.lo - pts, pts - g.hi)), axis=1)
        sd = box.copy()
        sd[box <= 0] = g.faces(pts[box <= 0])
        want = np.minimum(want, g.size + 0.3 * np.maximum(0.0, sd))
    assert np.allclose(got, want, rtol=1e-12, atol=0)


def _self_crossing_solid():
    """ONE solid whose two outer shells pass through each other (a CAD defect: the body overlaps itself)."""
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Solid

    b = BRep_Builder()
    solid = TopoDS_Solid()
    b.MakeSolid(solid)
    for box in (fx._box(0, 0, 0, 10, 10, 10), fx._box(5, 5, 5, 10, 10, 10)):
        ex = TopExp_Explorer(box, TopAbs_SHELL)
        b.Add(solid, TopoDS.Shell_s(ex.Current()))
    return solid


def _stage_facts(shape, names=None):
    """What the FEA stage reads for a file: its bodies, the clean check, the assembly measured."""
    from meshpipeline.cad import suspect_defects as SD
    from meshpipeline.cad.fea_measure import FACT_KEY
    from meshpipeline.cad.validity_brep import check_shape

    rec = A.record(shape, mm_per_unit=1.0, names=names)
    validity = check_shape(shape).as_dict()
    many = len(A.solids(shape)) > 1
    measured = {A.FACT_KEY: rec, **({"face_names": "Part_k_Face_j"} if many else {})}
    measured["suspects"] = SD.find(shape, measured, validity=validity)
    return {"solids": len(A.solids(shape)), "source_format": "step", "validity": validity, FACT_KEY: measured}


def test_a_part_that_overlaps_itself_is_a_warning_named_and_the_mesh_is_tried():
    """MESH-1 (Areen, 24 Oct): a readable solid is never stopped by our broken-CAD checks - the stage
    warns with the part and faces named, and the user goes on."""
    from meshpipeline.application import fea_check

    shape = fx._compound(_self_crossing_solid(), fx._box(30, 0, 0, 10, 10, 10))
    facts = _stage_facts(shape, names=["Housing", "Cover"])
    hit = next(r for r in facts["validity"]["reasons"] if r["code"] == "self_intersection")
    assert hit["details"]["bodies"] == [1]
    assert fea_check.blocker(facts) == ("", "", "")
    view = fea_check.fea_view(facts)
    assert view["can_proceed"] is True and view["single_part_only"] == ""
    # a crossing two measures confirm is said on the stage (fea_check._suspects) - the repair's inspection names
    # none here, so nothing says it twice
    said = " ".join(view["warnings"])
    assert "Part Housing (Part_1) may have faces crossing each other at Part_1_Face_" in said
    assert fea_check.TRY_ANYWAY in said and fea_check.TRY_ANYWAY in view["clean_summary"]


def test_a_single_part_that_overlaps_itself_is_a_warning_too():
    from meshpipeline.application import fea_check

    facts = _stage_facts(_self_crossing_solid())
    assert fea_check.blocker(facts) == ("", "", "")
    said = fea_check.warnings(facts)
    assert said and said[0].startswith("The part may have faces crossing each other at Face_")


def test_parts_that_pass_into_each_other_are_no_stop_and_nothing_is_healed():
    from meshpipeline.application import fea_check
    from meshpipeline.cad.fea_measure import FACT_KEY

    shape = fx.overlapping_blocks()
    facts = _stage_facts(shape)
    assert any(r["code"] == "bodies_overlap" for r in facts["validity"]["reasons"])
    assert fea_check.blocker(facts) == ("", "", "")
    assert fea_check.fea_view(facts)["can_proceed"] is True
    rec = facts[FACT_KEY][A.FACT_KEY]
    assert [i["kind"] for i in rec["interfaces"]] == ["overlap"]



def test_an_assembly_solver_file_that_fails_is_left_out_not_the_deck(tmp_path, monkeypatch):
    from meshpipeline.engines import fea_assembly_deck as AD

    monkeypatch.setattr(AD, "write_inp", lambda path, prep, **k: (Path(path).write_text("INP"), {"file": "mesh.inp"})[1])
    monkeypatch.setattr(AD, "write_bdf", lambda path, prep, **k: (Path(path).write_text("BDF"), {"file": "mesh.bdf"})[1])

    def broken(path, prep, **k):
        Path(path).write_text("half")
        raise MemoryError("cdb")

    monkeypatch.setattr(AD, "write_cdb", broken)
    out = AD.write_all(tmp_path, prep=None)
    assert out["deck"] == {"file": "mesh.inp"} and out["nastran"] == {"file": "mesh.bdf"}
    assert "MemoryError" in out["ansys"]["error"] and not (tmp_path / "mesh.cdb").exists()


def test_the_histogram_on_every_core_is_the_one_on_one_core(monkeypatch):
    """Planning measures the octree in worker processes (the caldera took 25 minutes on one core):
    every cube is its own, so the histogram must be the same to the bit."""
    from meshpipeline.engines import fea_size_field as SF

    surf = _cube_surface([(0, 0, 0, 40), (40, 0, 0, 10), (0, 40, 0, 20)])
    zones = [{"id": "F0", "kind": "hole", "faces": ["Part_1_Face_2"], "size_m": 0.6e-3, "reach_m": 0.5e-3}]
    zones += [{"id": f"P{k}", "kind": "part", "faces": [f"Part_{k}_Face_{j}" for j in range(1, 7)],
               "size_m": s, "reach_m": 0.0, "part": f"Part_{k}"} for k, s in ((1, 6.9e-3), (2, 1.7e-3), (3, 3.5e-3))]
    field = SF.SizeField(surf, zones, growth=1.3)
    monkeypatch.setattr(SF, "PARALLEL_MIN_POINTS", 50)
    one = field.histogram(coarsest=8e-3, per_h3=6.0, workers=1)
    many = field.histogram(coarsest=8e-3, per_h3=6.0, workers=3)
    assert one.cubes == many.cubes and one.cubes > 1000 and one.rows == many.rows


def test_the_planning_workers_never_run_the_callers_script_again(tmp_path):
    """The histogram workers are plain child processes: a calling script with no main guard (a lab
    harness) is not re-run in them, as multiprocessing spawn would (24 Oct, the watchdog lab run)."""
    import subprocess
    import sys

    script = tmp_path / "no_guard.py"
    script.write_text(
        "import numpy as np\n"
        "from tests.unit.engines.test_fea_assembly import _cube_surface\n"
        "from meshpipeline.engines import fea_size_field as SF\n"
        "SF.PARALLEL_MIN_POINTS = 50\n"
        "f = SF.SizeField(_cube_surface([(0, 0, 0, 40)]), [], growth=1.3)\n"
        "h = f.histogram(coarsest=8e-3, per_h3=6.0, workers=2)\n"
        "print(\"RAN\", h.cubes)\n")
    import os
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(__file__).resolve().parents[3]), *sys.path])}
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=300, env=env)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.count("RAN") == 1


def test_a_volume_the_fill_left_empty_is_found():
    """fc_computer_desk (24 Oct): gmsh warned "No elements in volume 5" and carried on; the part's faces
    then crashed the deck writer. An empty volume is now a failed fill, named."""
    from meshpipeline.engines.gmsh.fea_adapter import empty_volumes

    class _Mesh:
        @staticmethod
        def getElements(dim, tag):
            return ([4], [[1, 2, 3]] if tag != 5 else [[]], [[]])

    gm = SimpleNamespace(model=SimpleNamespace(mesh=_Mesh()))
    assert empty_volumes(gm, [1, 5, 7]) == [5]


def test_suspected_defects_are_renamed_with_the_assembly():
    """MESH-2 holds the faces the mesher failed on (Part_k_Face_j) against the flagged ones: they must be
    named alike (fw_hinge_r, 24 Oct: Face_77 against Part_1_Face_77 never matched)."""
    rec = {"suspects": [{"kind": "fold", "faces": ["Face_2", "Face_3"]}]}
    out = A.rename_record(rec, ["Part_1_Face_1", "Part_1_Face_2", "Part_2_Face_1"])
    assert out["suspects"][0]["faces"] == ["Part_1_Face_2", "Part_2_Face_1"]


def test_a_bonded_assembly_with_many_parts_passing_into_each_other_is_tied_from_the_start(tmp_path):
    """lp_lptl_support (25 Oct): welded tubes passing into each other in 26 pieces; its fused mesh ran
    past the 230-minute wall. That many pieces is staged apart and tied before any pass."""
    n = A.TIE_FIRST_PIECES
    many = A.stage(fx.overlapping_chain(n + 1), A.BONDED, tmp_path / "many")      # n pieces
    assert many["mode"] == A.PAIR_TIE
    assert many["tie_first"] == {"overlap_pieces": n, "overlap_pairs": n, "at": n}
    assert any("too many to mesh as one piece" in t for t in many["notes"])
    few = A.stage(fx.overlapping_chain(n), A.BONDED, tmp_path / "few")
    assert few["mode"] == A.PAIR_BONDED and few["tie_first"] is None
    # contact is staged apart anyway: nothing to decide
    assert A.stage(fx.overlapping_chain(n + 1), A.CONTACT,
                   tmp_path / "contact")["tie_first"] is None

