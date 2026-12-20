# Responsibility: Pin the ground plane end to end: a body on the ground is admitted with one body
# wall, the domain lays the box floor under it as the wall patch "ground", a body free in the flow
# keeps all six faces far field, and the gates judge the body - not the floor.
from __future__ import annotations

import re

import pytest

from meshpipeline.engines.admission import AdmissionEvidence, PatchSummary
from meshpipeline.engines.ground_contact import GRAZING, SEATED, GroundContact
from meshpipeline.engines.registry import get_spec
from meshpipeline.engines.snappy import snappy_runner as R

# the car the user uploaded: one solid, one unnamed region, sitting on z = 0
ONE_REGION = {"region_count": 1, "region_names": ["ahmed_variant_001"]}
CAR_ON_GROUND = [("car", "wall"), ("ground", "wall"), ("farfield", "farfield")]


def _ev(engine, patches, facts=None, purpose="external_cfd"):
    return AdmissionEvidence(
        engine=engine, purpose=purpose, input_kind="solid-body", dimensionality="3D",
        surface_analysis=facts, patches=tuple(PatchSummary(n, t) for n, t in patches))


def _codes(engine, patches, facts=None, purpose="external_cfd"):
    return {r.code for r in get_spec(engine).admit(_ev(engine, patches, facts, purpose))}


# the gate

class TestTheGateCountsOnlyTheBody:
    def test_car_ground_farfield_on_a_one_region_body_is_admitted(self):
        assert _codes("snappy", CAR_ON_GROUND, ONE_REGION) == set()

    def test_the_observed_refusal_no_longer_appears_for_this_shape(self):
        # 2026-09-28 on shared dev: "cannot deliver the two requested wall patches because the
        # geometry is a single unnamed region". The ground is not a region, so there is one wall.
        from meshpipeline.agents.intake.validation import preview_admission
        v = preview_admission("snappy", "external_cfd", "solid-body", "3D",
                              patches=[{"name": n, "type": t} for n, t in CAR_ON_GROUND],
                              engine_params={}, geometry_facts=ONE_REGION)
        assert v["verdict"] == "supported", v
        assert "unnamed" not in v["safe_user_message"].lower()

    def test_the_ground_does_not_hide_a_real_arity_problem(self):
        # two BODY walls on a one-region file is still a file that names nothing
        patches = [("wing", "wall"), ("fuselage", "wall"), ("ground", "wall"),
                   ("farfield", "farfield")]
        assert "multiple_wall_patches_unsupported" in _codes("snappy", patches, ONE_REGION)

    def test_capitalisation_of_the_ground_does_not_matter(self):
        patches = [("car", "wall"), ("Ground", "wall"), ("farfield", "farfield")]
        assert _codes("snappy", patches, ONE_REGION) == set()

    def test_a_second_spelling_of_the_ground_is_not_a_body_wall(self):
        # ground + Ground and no body: both are the floor, so the body wall is still missing
        patches = [("ground", "wall"), ("Ground", "wall"), ("farfield", "farfield")]
        assert "missing_wall_patch" in _codes("snappy", patches, ONE_REGION)

    def test_a_ground_with_no_body_wall_asks_for_the_body(self):
        rejections = get_spec("snappy").admit(
            _ev("snappy", [("ground", "wall"), ("farfield", "farfield")], ONE_REGION))
        missing = [r for r in rejections if r.code == "missing_wall_patch"]
        assert missing and "body" in missing[0].message

    def test_inside_a_duct_a_wall_called_ground_is_just_a_wall(self):
        # only an EXTERNAL flow has a far-field box with a floor; internal walls keep counting
        patches = [("wall", "wall"), ("ground", "wall"), ("inlet", "inlet"), ("outlet", "outlet")]
        assert "multiple_wall_patches_unsupported" in _codes(
            "snappy", patches, {"region_count": 1, "region_names": ["pipe"]},
            purpose="internal_cfd")


class TestAnEngineWithoutAFloorRefusesWithAWayOn:
    def test_cfmesh_refuses_the_ground_up_front(self):
        rejections = get_spec("cfmesh").admit(_ev("cfmesh", CAR_ON_GROUND, ONE_REGION))
        ground = [r for r in rejections if r.code == "ground_plane_unsupported"]
        assert ground and ground[0].phase == "declared"
        assert "drop 'ground'" in ground[0].message
        assert "engine that builds a ground plane" in ground[0].message

    def test_the_refusal_is_a_hard_impossibility_at_intake(self):
        from meshpipeline.agents.intake.validation import preview_admission
        v = preview_admission("cfmesh", "external_cfd", "solid-body", "3D",
                              patches=[{"name": n, "type": t} for n, t in CAR_ON_GROUND],
                              engine_params={}, geometry_facts=ONE_REGION)
        assert v["verdict"] == "impossible"
        assert "ground_plane_unsupported" in v["blocking_rule_codes"]

    def test_snappy_declares_it_can_lay_the_floor(self):
        assert get_spec("snappy").supports_ground_plane is True

    def test_cfmesh_builder_path_stops_before_a_build(self, tmp_path):
        from meshpipeline.engines.cfmesh import cfmesh_runner as C
        (tmp_path / "flow_topology").write_text("external")
        out = C.configure_mesh(tmp_path, geometry_file="input.stl", strategy={},
                               wall_patch="car",
                               contract_patches=[{"name": n, "type": t} for n, t in CAR_ON_GROUND],
                               args={}, cell_budget=1_000_000)
        assert out["success"] is False and "ground" in out["error"]


# intake validation

def _submission(**over):
    base = {
        "domain": "car on the ground", "engine_params": {},
        "request_txt": "Air over a car body at 40 m/s; the car sits on the ground. " * 3,
        "review_brief_txt": "The car is captured, the ground is a wall, the far field is open. " * 2,
        "mesh_engine": "snappy", "engine_source": "user_direct", "purpose": "external_cfd",
        "input_kind": "solid-body", "dimensionality": "3D", "flow_axis": "+x",
        "patches": [{"name": n, "type": t} for n, t in CAR_ON_GROUND],
    }
    base.update(over)
    from meshpipeline.agents.intake.validation import validate_submission
    return validate_submission(base)


class TestIntakeValidation:
    def test_a_grounded_car_submission_has_no_patch_errors(self):
        errs = _submission()
        assert not any("patch" in e.lower() or "ground" in e.lower() for e in errs), errs

    def test_a_ground_that_is_not_a_wall_is_refused(self):
        errs = _submission(patches=[{"name": "car", "type": "wall"},
                                    {"name": "ground", "type": "farfield"},
                                    {"name": "farfield", "type": "farfield"}])
        assert any("floor of the far-field box" in e for e in errs), errs

    def test_a_ground_under_a_flow_along_z_is_refused(self):
        errs = _submission(flow_axis="-z")
        assert any("runs into the ground" in e and "up in this file is +z" in e for e in errs), errs

    def test_the_ground_is_declared_once(self):
        errs = _submission(patches=[{"name": "car", "type": "wall"},
                                    {"name": "ground", "type": "wall"},
                                    {"name": "Ground", "type": "wall"},
                                    {"name": "farfield", "type": "farfield"}])
        assert any("declare it once" in e for e in errs), errs


# the domain builder

ANALYSIS = {"bbox_min": [0.0, -0.2, 0.0], "bbox_max": [1.0, 0.2, 0.3], "L": 1.0,
            "extent": [1.0, 0.4, 0.3]}
STRATEGY = {"domain_margin": {"up": 5, "down": 10, "side": 5, "vert": 5}}
REC = {"base_cell": 0.1, "surface_level": [4, 4], "afford_level": 4, "feature_level": 5,
       "distance_bands": [(0.2, 3), (0.8, 2)], "resolve_feature_angle": 30}
# the two ways a body meets the floor (engines/ground_contact.py measures which)
GRAZING_CONTACT = GroundContact(GRAZING, lowest_z=0.0, floor_z=0.006, height=0.3,
                                contact_angle_deg=21.0, seat_area_m2=0.3,
                                footprint=((0.0, -0.2), (1.0, 0.2)), capped=True,
                                line_points=((0.0, -0.2, 0.006), (1.0, -0.2, 0.006),
                                             (1.0, 0.2, 0.006), (0.0, 0.2, 0.006)),
                                line_edges=((0, 1), (1, 2), (2, 3), (0, 3)))
SEATED_CONTACT = GroundContact(SEATED, lowest_z=0.0, floor_z=0.0, height=0.3,
                               contact_angle_deg=90.0, seat_area_m2=0.4,
                               footprint=((0.0, -0.2), (1.0, 0.2)))


class TestTheDomainLaysTheFloor:
    @pytest.mark.parametrize("flow_axis", [None, "+x", "-y"])
    def test_the_floor_sits_at_the_bodys_lowest_point(self, flow_axis):
        dmin, dmax = R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis=flow_axis, ground=True)
        assert dmin[2] == ANALYSIS["bbox_min"][2]

    @pytest.mark.parametrize("flow_axis", [None, "+x", "-y"])
    def test_every_other_margin_is_the_ungrounded_one(self, flow_axis):
        free = R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis=flow_axis)
        grounded = R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis=flow_axis, ground=True)
        assert grounded[1] == free[1]                       # every max face, the top included
        assert grounded[0][:2] == free[0][:2]               # both horizontal min faces
        assert free[0][2] < ANALYSIS["bbox_min"][2]         # the free body keeps room below

    def test_a_flow_along_z_cannot_share_the_floors_axis(self):
        with pytest.raises(ValueError):
            R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis="+z", ground=True)

    @pytest.mark.parametrize("flow_axis", [None, "+x", "-y"])
    def test_a_grazing_contact_raises_the_floor_into_the_body(self, flow_axis):
        free = R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis=flow_axis)
        dmin, dmax = R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis=flow_axis,
                                            ground=True, contact=GRAZING_CONTACT)
        assert dmin[2] == GRAZING_CONTACT.floor_z > ANALYSIS["bbox_min"][2]
        assert dmax == free[1] and dmin[:2] == free[0][:2]      # only the floor moved

    def test_a_seated_contact_keeps_the_floor_at_the_lowest_point(self):
        dmin, _dmax = R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis="+x", ground=True,
                                             contact=SEATED_CONTACT)
        assert dmin[2] == ANALYSIS["bbox_min"][2]

    def test_a_contact_without_a_ground_lays_no_floor(self):
        assert (R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis="+x",
                                       contact=GRAZING_CONTACT)
                == R.domain_from_strategy(ANALYSIS, STRATEGY, flow_axis="+x"))


def _render(tmp_path, *, ground=None, symmetry=None, flow_axis="+x", contact=None):
    (tmp_path / "system").mkdir(parents=True, exist_ok=True)
    dmin, dmax = R.domain_from_strategy(ANALYSIS, STRATEGY, symmetry, flow_axis=flow_axis,
                                        ground=bool(ground), contact=contact)
    summary = R.render_snappy_case(
        tmp_path, surface_name="car", feature_file="car.eMesh", analysis=ANALYSIS,
        recommendation=REC, domain_min=dmin, domain_max=dmax, strategy={},
        dimensionality="3D", symmetry=symmetry, ground=ground, contact=contact)
    return summary, (tmp_path / "system" / "blockMeshDict").read_text()


def _farfield_faces(bm: str) -> list[str]:
    ff = re.search(r"farfield \{ type patch; faces \((.*?)\); \}", bm).group(1)
    return re.findall(r"\([0-9 ]+\)", ff)


class TestTheBlockMeshBoundary:
    def test_the_floor_is_the_wall_patch_ground(self, tmp_path):
        summary, bm = _render(tmp_path, ground="ground")
        assert "ground { type wall; faces ((0 3 2 1)); }" in bm       # the z-min face
        assert summary["ground"] == {"patch": "ground", "floor_z": 0.0}

    def test_the_other_five_faces_stay_farfield(self, tmp_path):
        _summary, bm = _render(tmp_path, ground="ground")
        faces = _farfield_faces(bm)
        assert len(faces) == 5 and "(0 3 2 1)" not in faces

    def test_an_ungrounded_body_keeps_all_six_faces_farfield(self, tmp_path):
        summary, bm = _render(tmp_path)
        assert len(_farfield_faces(bm)) == 6
        assert "type wall" not in bm and "ground" not in summary

    def test_the_ungrounded_box_is_byte_for_byte_the_old_one(self, tmp_path):
        _summary, bm = _render(tmp_path)
        assert ("boundary (farfield { type patch; faces "
                "((0 3 2 1)(4 5 6 7)(0 1 5 4)(2 3 7 6)(1 2 6 5)(0 4 7 3)); });") in bm

    def test_a_half_car_on_the_ground_carries_both_planes(self, tmp_path):
        half = {**ANALYSIS, "bbox_min": [0.0, 0.0, 0.0]}
        sym = {"axis": 1, "pos": 0.0, "side": "min", "name": "symmetry"}   # cut on y = 0
        (tmp_path / "system").mkdir(parents=True, exist_ok=True)
        dmin, dmax = R.domain_from_strategy(half, STRATEGY, sym, flow_axis="+x", ground=True)
        R.render_snappy_case(tmp_path, surface_name="car", feature_file="car.eMesh",
                             analysis=half, recommendation=REC, domain_min=dmin,
                             domain_max=dmax, strategy={}, symmetry=sym, ground="ground")
        bm = (tmp_path / "system" / "blockMeshDict").read_text()
        assert "symmetry { type symmetryPlane; faces ((0 1 5 4)); }" in bm
        assert "ground { type wall; faces ((0 3 2 1)); }" in bm
        assert len(_farfield_faces(bm)) == 4

    def test_a_symmetry_plane_on_the_floor_cannot_also_be_the_ground(self, tmp_path):
        sym = {"axis": 2, "pos": 0.0, "side": "min", "name": "symmetry"}
        with pytest.raises(ValueError):
            _render(tmp_path, ground="ground", symmetry=sym)

    def test_the_seed_point_stays_in_the_fluid_above_the_floor(self, tmp_path):
        summary, _bm = _render(tmp_path, ground="ground")
        loc = summary["location_in_mesh"]
        assert loc[2] > ANALYSIS["bbox_min"][2]
        assert loc[0] < ANALYSIS["bbox_min"][0]          # upstream of the car, clear of it

    def test_a_raised_floor_is_the_box_bottom_and_is_recorded(self, tmp_path):
        summary, bm = _render(tmp_path, ground="ground", contact=GRAZING_CONTACT)
        assert "ground { type wall; faces ((0 3 2 1)); }" in bm
        # the four bottom vertices sit on the raised floor
        verts = re.findall(r"\(([-0-9.e]+) ([-0-9.e]+) ([-0-9.e]+)\)",
                           bm.split("vertices (")[1].split(");")[0])
        assert [float(v[2]) for v in verts[:4]] == [GRAZING_CONTACT.floor_z] * 4
        level = summary["ground"].pop("contact_line_level")
        assert summary["ground"] == {"patch": "ground", "floor_z": 0.006, "contact": GRAZING,
                                     "penetration_m": 0.006, "contact_angle_deg": 21.0}
        assert summary["surface_level"][1] <= level <= summary["surface_level"][1] + 2
        # the seed point is still in the fluid: above the raised floor, upstream of the body
        loc = summary["location_in_mesh"]
        assert loc[2] > GRAZING_CONTACT.floor_z and loc[0] < ANALYSIS["bbox_min"][0]

    def test_the_cut_is_a_feature_line_the_mesher_refines_and_snaps_to(self, tmp_path):
        summary, bm = _render(tmp_path, ground="ground", contact=GRAZING_CONTACT)
        shm = (tmp_path / "system" / "snappyHexMeshDict").read_text()
        level = summary["ground"]["contact_line_level"]
        assert (f'features ( {{ file "car.eMesh"; level {summary["feature_level"]}; }} '
                f'{{ file "{R.CONTACT_LINE_FILE}"; level {level}; }} );') in shm
        # cells on the line no larger than the cut is deep, unless the two-level cap stops it
        verts = re.findall(r"\(([-0-9.e]+) ([-0-9.e]+) ([-0-9.e]+)\)",
                           bm.split("vertices (")[1].split(");")[0])
        div = [int(v) for v in re.search(r"\((\d+) (\d+) (\d+)\) simpleGrading", bm).groups()]
        lo, hi = [float(c) for c in verts[0]], [float(c) for c in verts[6]]
        base = max((hi[i] - lo[i]) / div[i] for i in range(3))
        smax = summary["surface_level"][1]
        assert base / 2 ** level <= GRAZING_CONTACT.penetration_m or level == smax + 2
        # the line itself: an OpenFOAM featureEdgeMesh, every point on the raised floor
        emesh = (tmp_path / "constant" / "triSurface" / R.CONTACT_LINE_FILE).read_text()
        assert "class featureEdgeMesh;" in emesh
        body = emesh.split("}\n", 1)[1]
        pts = re.findall(r"\(([-0-9.e]+) ([-0-9.e]+) ([-0-9.e]+)\)", body)
        assert len(pts) == 4 and {float(p[2]) for p in pts} == {0.006}
        assert body.endswith("\n4\n(\n(0 1)\n(1 2)\n(2 3)\n(0 3)\n)\n")

    def test_a_replan_without_a_cut_takes_the_line_away(self, tmp_path):
        _render(tmp_path, ground="ground", contact=GRAZING_CONTACT)
        _render(tmp_path, ground="ground", contact=SEATED_CONTACT)
        assert not (tmp_path / "constant" / "triSurface" / R.CONTACT_LINE_FILE).exists()
        assert R.CONTACT_LINE_FILE not in (tmp_path / "system" / "snappyHexMeshDict").read_text()

    def test_an_ungrounded_case_is_unchanged_by_a_stray_contact(self, tmp_path):
        # the contact only means something under a floor: a free body's case is the old one
        _render(tmp_path / "a")
        _render(tmp_path / "b", contact=GRAZING_CONTACT)
        for name in ("blockMeshDict", "snappyHexMeshDict"):
            assert ((tmp_path / "a" / "system" / name).read_bytes()
                    == (tmp_path / "b" / "system" / name).read_bytes())
        assert not (tmp_path / "b" / "constant" / "triSurface" / R.CONTACT_LINE_FILE).exists()

    def test_a_seated_body_gets_the_case_it_always_had(self, tmp_path):
        _render(tmp_path / "a", ground="ground")
        _render(tmp_path / "b", ground="ground", contact=SEATED_CONTACT)
        for name in ("blockMeshDict", "snappyHexMeshDict"):
            assert ((tmp_path / "a" / "system" / name).read_bytes()
                    == (tmp_path / "b" / "system" / name).read_bytes())
        assert not (tmp_path / "b" / "constant" / "triSurface" / R.CONTACT_LINE_FILE).exists()


# the gates that judge the built mesh

def _manifest(box_zmin: float, patch_types: dict, topology="external") -> dict:
    return {"flow_topology": topology, "patch_types": patch_types,
            "geometry": {"domain_box": {"xmin": -5.0, "xmax": 11.0, "ymin": -5.2, "ymax": 5.2,
                                        "zmin": box_zmin, "zmax": 5.3},
                         "body_bbox": {"xmin": 0.0, "xmax": 1.0, "ymin": -0.2, "ymax": 0.2,
                                       "zmin": 0.0, "zmax": 0.3}}}


class TestTheExtentGateMeasuresTheRoomAbove:
    ASKED = {"upstream": 5.0, "downstream": 10.0, "lateral": 5.0, "vertical": 5.0}
    GROUNDED = {"car": "wall", "ground": "wall", "farfield": "farfield"}

    def test_a_grounded_box_passes_on_the_room_above(self):
        from meshpipeline.engines.domain_extent_gate import evaluate_domain_extents
        v = evaluate_domain_extents(self.ASKED, 1.0, _manifest(0.0, self.GROUNDED),
                                    flow_axis="+x")
        assert v.status == "pass", v.detail

    def test_the_same_box_without_a_ground_touches_the_body(self):
        from meshpipeline.engines.domain_extent_gate import evaluate_domain_extents
        v = evaluate_domain_extents(self.ASKED, 1.0,
                                    _manifest(0.0, {"car": "wall", "farfield": "farfield"}),
                                    flow_axis="+x")
        assert v.status == "block" and "vertical" in v.detail

    def test_the_room_above_is_still_judged(self):
        from meshpipeline.engines.domain_extent_gate import evaluate_domain_extents
        m = _manifest(0.0, self.GROUNDED)
        m["geometry"]["domain_box"]["zmax"] = 1.3              # 1 length above, 5 asked
        v = evaluate_domain_extents(self.ASKED, 1.0, m, flow_axis="+x")
        assert v.status == "block" and "vertical" in v.detail


class TestTheBodyIsJudgedNotTheFloor:
    def test_ground_faces_are_not_body_faces(self):
        from meshpipeline.engines.quality_criteria import measurements_from_manifest
        m = {"flow_topology": "external", "quality": {},
             "patch_types": {"car": "wall", "ground": "wall", "farfield": "farfield"},
             "patch_face_counts": {"car": 0, "ground": 900, "farfield": 300}}
        assert measurements_from_manifest(m)["wall_faces"] is None     # the body was lost

    def test_body_faces_still_count(self):
        from meshpipeline.engines.quality_criteria import measurements_from_manifest
        m = {"flow_topology": "external", "quality": {},
             "patch_types": {"car": "wall", "ground": "wall", "farfield": "farfield"},
             "patch_face_counts": {"car": 500, "ground": 900, "farfield": 300}}
        assert measurements_from_manifest(m)["wall_faces"] == 500

    @pytest.mark.parametrize("order", [["ground", "car"], ["car", "ground"]])
    def test_the_contract_wall_is_the_body_whichever_order(self, tmp_path, order):
        from meshpipeline.engines.workspace_facts import contract_wall_patch
        lines = [f"  • {n}  →  type wall" for n in order] + ["  • farfield  →  type farfield"]
        (tmp_path / "patches_contract.txt").write_text("\n".join(lines) + "\n")
        assert contract_wall_patch(tmp_path) == "car"

    def test_surface_capture_compares_the_body_not_the_floor(self, tmp_path):
        vtk = tmp_path / "VTK" / "case_1" / "boundary"
        vtk.mkdir(parents=True)
        for n in ("car", "ground"):
            (vtk / f"{n}.vtp").write_text("")
        (tmp_path / "input.stl").write_text("solid x\nendsolid x\n")
        pair = R.surface_capture_reference(tmp_path, {"ground": "wall", "car": "wall"})
        assert pair is not None and pair[0].name == "car.vtp"


# the words the intake reads

class TestTheIntakeIsToldTheGroundIsTheDomains:
    def test_the_confirmation_names_the_ground_as_domain_built(self):
        from types import SimpleNamespace

        from meshpipeline.contracts.geometry_fields import external_declaration
        lines = external_declaration(SimpleNamespace(flow_axis="+x", grounded=True,
                                                     reference_length_mm=1044, extents={}))
        said = " ".join(lines)
        assert "stands on the ground" in said
        assert "wall patch named ground" in said and "domain builds" in said

    def test_the_geometry_check_block_says_it_is_never_a_geometry_patch(self):
        from meshpipeline.agents.intake.agent import _block_geometry_check
        block = _block_geometry_check()
        assert "the ground is produced by the domain" in block
        assert "`ground` with type wall" in block
        assert "never a region of the geometry" in block


# the driver


