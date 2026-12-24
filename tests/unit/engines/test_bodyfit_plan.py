# Responsibility: Verify the body-fitted route's pure rules: the wall cell (PLAN-cfd-9), the layer stack (CFDREQ-55), the A-then-B pick (LAD-cfd-17), the not-closed words, the box faces and the native record's reading.
# Boundaries: pure functions and small files only; no mesher runs.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import plan as P


def test_the_wall_cell_follows_the_body_size_not_its_length_along_the_flow():
    # a rotor: 100 mm across, 19 mm along the flow - sized on its 100 mm, never on the 19 mm
    h, why = P.wall_size(0.100, None)
    assert h == pytest.approx(0.100 / P.WALL_DIVISIONS)
    assert "size" in why


def test_a_thin_part_makes_the_wall_cell_finer_but_never_under_the_floor():
    h, why = P.wall_size(0.064, 0.0002)          # a 0.2 mm fin on a 64 mm body: 0.8 mm cells (4 x 0.2), not 1 mm
    assert h == pytest.approx(0.0008)
    assert "four times the body's narrowest width" in why
    h, _ = P.wall_size(0.064, 0.0004)            # PLAN-cfd-9 amended: a 0.4 mm fin no longer sets it (1.6 mm > 1 mm)
    assert h == pytest.approx(0.001)             # - its own edges get half its thickness (PLAN-cfd-10)
    h, why = P.wall_size(0.064, 1e-6)            # a sliver reading: held at D / 400
    assert h == pytest.approx(0.064 / P.MIN_WALL_DIVISIONS)
    h, _ = P.wall_size(0.064, 0.05)              # a thick body: the size rule alone
    assert h == pytest.approx(0.001)


def test_the_far_and_wake_cells_scale_with_the_ruler_and_never_go_under_the_wall_cell():
    assert P.far_size(0.06, 0.001) == pytest.approx(0.03)
    assert P.far_size(0.001, 0.002) == pytest.approx(0.002)
    assert P.wake_size(0.064, 0.001) == pytest.approx(0.002)
    assert P.wake_size(0.640, 0.001) == pytest.approx(0.02)


def test_the_wake_box_runs_downstream_of_the_body_inside_the_domain():
    lo, hi = P.wake_box([0, 0, 0], [1, 0.2, 0.1], 0, 1, 1.0, [-10, -10, -10], [1.5, 10, 10])
    assert lo[0] == 0 and hi[0] == 1.5                       # cut at the outlet
    assert lo[1] == pytest.approx(-0.1) and hi[1] == pytest.approx(0.3)
    lo, hi = P.wake_box([0, 0, 0], [1, 0.2, 0.1], 0, -1, 1.0, [-10, -10, -10], [10, 10, 10])
    assert hi[0] == 1 and lo[0] == pytest.approx(-2.0)       # flow toward -x: the wake is on the low side


def test_the_budget_coarsens_the_wall_cell_and_says_so():
    h, est, words = P.fit_budget(wall_m=0.001, budget=1000, estimate=lambda hh: int(4000 * (0.001 / hh) ** 2))
    assert h > 0.001 and est <= 1000 and "coarser" in words
    h, est, words = P.fit_budget(wall_m=0.001, budget=10**9, estimate=lambda hh: 5000)
    assert h == 0.001 and words == ""


def test_with_nothing_asked_the_stack_is_ours():
    lay = P.layer_plan(0.001)
    assert lay["layers"] == P.DEFAULT_LAYERS
    top = lay["first_m"] * lay["growth"] ** (lay["layers"] - 1)
    assert top == pytest.approx(P.LAST_LAYER_REL * 0.001)


def test_the_not_closed_words_are_plain_and_say_the_way_on():
    w = P.not_closed_words(166, 214)
    assert w == ("Your file is not one closed solid (it has 166 loose faces and 214 open edges), so hex core "
                 "cannot wrap it. No other mesher was tried in its place: the file needs closing first, or another "
                 "mesher.")
    assert "(it has 1 open edge)" in P.not_closed_words(0, 1)
    assert "standard mesher" not in w


def test_the_spec_round_trips(tmp_path):
    P.write_spec(tmp_path, {"wall_m": 0.001, "layers": 5})
    assert P.read_spec(tmp_path) == {"wall_m": 0.001, "layers": 5}
    assert P.read_spec(tmp_path / "nowhere") == {}


def test_the_width_measure_reads_a_plate_thickness():
    from meshpipeline.engines.bodyfit.staging import narrowest_width, surface_facts
    # a 100 x 50 x 2 mm plate as 12 triangles (metres)
    lo, hi = np.array([0, 0, 0]), np.array([0.1, 0.05, 0.002])
    c = [np.array([(lo, hi)[i][0], (lo, hi)[j][1], (lo, hi)[k][2]]) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    q = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = np.array([[c[a], c[b], c[d]] for a, b, cc, d in q for (a, b, d) in ((a, b, cc), (a, cc, d))])
    f = surface_facts(tris)
    assert f["extent"] == pytest.approx(0.1)
    assert f["area"] == pytest.approx(2 * (0.1 * 0.05 + 0.1 * 0.002 + 0.05 * 0.002))
    assert narrowest_width(tris) == pytest.approx(0.002, rel=0.05)


def test_the_review_surface_names_the_body_and_the_box(tmp_path):
    from meshpipeline.cad.stl_io import read_stl_solids
    from meshpipeline.engines.bodyfit.driver import _review_stl
    tri = np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]]], float)
    _review_stl(tmp_path, tri, "body", "farfield", [-1, -1, -1], [2, 2, 2])
    solids = read_stl_solids(tmp_path / "bodyfit_review.stl")
    assert set(solids) == {"body", "farfield"} and len(solids["farfield"]) == 12


def test_the_patch_names_are_the_intakes():
    from meshpipeline.engines.bodyfit.driver import _names
    assert _names([{"name": "car", "type": "wall"}, {"name": "far", "type": "farfield"}]) == {
        "wall_name": "car", "far_name": "far"}
    got = _names([{"name": "car", "type": "wall"}, {"name": "in", "type": "inlet"}, {"name": "out", "type": "outlet"}])
    assert got == {"wall_name": "car", "far_name": "farfield", "inlet_name": "in", "outlet_name": "out"}
    assert _names([]) == {"wall_name": "body", "far_name": "farfield"}


def test_the_finalize_counts_layers_against_the_plan(tmp_path):
    from meshpipeline.engines.layer_census import planned_first_of, requested_layers_for
    (tmp_path / P.SPEC_FILE).write_text(json.dumps({"layers": 8, "first_m": 2e-5}))
    assert requested_layers_for(tmp_path) == (8, 0, 8)
    # cfd.md R10: the user's words are Opus's to read; a count in request.txt never sets the hex core's target
    (tmp_path / "request.txt").write_text("please use 12 prism layers")
    assert requested_layers_for(tmp_path) == (8, 0, 8)
    assert planned_first_of(tmp_path) == pytest.approx(2e-5)


def test_a_grounded_body_and_an_open_file_are_in_the_turf():
    from meshpipeline.engines.home_turf import verdict
    from meshpipeline.engines.registry import get_spec
    spec = get_spec("bodyfit")
    assert verdict(spec, "external", {"ground": True}).severity != "outside"     # it lays the ground (ENG-11)
    # LAD-cfd-30 (rulebook 140): a file that is not one closed solid is wrapped into one clean wall first
    assert verdict(spec, "external", {"closed": False}).severity == "home"
    assert verdict(spec, "external", {"closed": True, "ground": False}).severity != "outside"
    assert spec.supports_ground_plane and not spec.no_ground_words


def _write(path, cls, body):
    path.write_text(f"FoamFile\n{{\n    version 2.0; format ascii; class {cls}; object x;\n}}\n{body}")


def test_the_broken_places_are_read_off_checkmeshs_sets(tmp_path):
    from meshpipeline.engines.bodyfit.bad_cells import bad_places
    pm = tmp_path / "constant" / "polyMesh"
    (pm / "sets").mkdir(parents=True)
    assert bad_places(tmp_path)[0].shape == (0, 3)
    _write(pm / "points", "vectorField", "4\n(\n(0 0 0)\n(1 0 0)\n(0 1 0)\n(0 0 1)\n)\n")
    _write(pm / "faces", "faceList", "4\n(\n3(0 2 1)\n3(0 1 3)\n3(0 3 2)\n3(1 2 3)\n)\n")
    _write(pm / "owner", "labelList", "4\n(\n0\n0\n0\n0\n)\n")
    _write(pm / "sets" / "skewFaces", "faceSet", "1\n(\n3\n)\n")
    _write(pm / "sets" / "zeroVolumeCells", "cellSet", "1\n(\n0\n)\n")
    places, counts = bad_places(tmp_path)
    assert counts == {"skewFaces": 1, "zeroVolumeCells": 1}
    assert len(places) == 2                                        # face 3, and cell 0 placed at its face 0
    assert any(np.allclose(p, [1 / 3, 1 / 3, 1 / 3]) for p in places)


def test_no_layer_words_say_the_bare_share_plainly():
    assert P.no_layer_words(None) == ""
    assert P.no_layer_words(99.95) == ""
    assert "2.5% of the wall" in P.no_layer_words(97.5)
    assert "sharp edges" in P.no_layer_words(60.0) and "40% of the wall" in P.no_layer_words(60.0)


def test_the_plan_aims_at_the_cells_built_without_asking(monkeypatch):
    import meshpipeline.settings.policy as polcfg
    monkeypatch.setattr(polcfg, "CELL_BUILD_WITHOUT_ASKING", 20_000_000)
    from meshpipeline.contracts import mesh_machine as MM
    assert P.cell_aim() == min(20_000_000, MM.ceiling_cells())          # never past the largest machine
    assert P.cell_aim() > 4_000_000
    # the impeller of 1 Dec: 4.5 M at its 1.74 mm wall cell - built as the part asks, nothing coarsened
    est = lambda hh: int(4_514_352 * (0.00174 / hh) ** 2)          # noqa: E731
    h, n, words = P.fit_budget(wall_m=0.00174, budget=P.cell_aim(), estimate=est)
    assert h == pytest.approx(0.00174) and n == est(0.00174) and words == ""


def test_past_the_aim_the_words_say_what_the_part_needs():
    est = lambda hh: int(30_000_000 * (0.001 / hh) ** 2)            # noqa: E731
    h, n, words = P.fit_budget(wall_m=0.001, budget=20_000_000, estimate=est)
    assert h > 0.001 and n <= 20_000_000
    # told to the engineer, who sets the count or the wall size on the build - never words for the user to type
    assert "30 million" in words and "20 million" in words and "count target" in words and "type" not in words
