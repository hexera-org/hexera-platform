# Responsibility: Pin SHMESH-23 as it works since 22 December 2026 - the element count a user asks sets one element size, by a count measured on the part (engines/shell_count: the open areas, and the ground round every hole and arc), the same for the card and the mesh.
# Boundaries: plates built with OpenCASCADE, their mid-surfaces extracted in-process; one small real shell mesh.
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from tests.unit.engines.test_shell_structured import _plate_with_holes

from meshpipeline.engines import shell_count as SCN
from meshpipeline.engines import shell_plan as P


def _inputs(folder, holes, size):
    from meshpipeline.engines.gmsh import shell_adapter as SA

    brep, rec = _plate_with_holes(folder, holes, size=size)
    return brep, rec, SA.plan_inputs(brep, rec, mm_per_unit=1.0)


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    """A 2 m web with four groups of nine bolt holes (what a beam's splice has)."""
    holes = [(cx + dx, y, 17.4) for cx in (250.0, 750.0, 1250.0, 1750.0) for dx in (-80.0, 0.0, 80.0)
             for y in (70.0, 150.0, 230.0)]
    return _inputs(tmp_path_factory.mktemp("web"), holes, (2000.0, 300.0, 10.0))


def test_the_ground_round_a_hole_is_the_faces_own_and_is_shared_between_holes(tmp_path):
    _b, _r, one = _inputs(tmp_path, [(100.0, 100.0, 20.0)], (200.0, 200.0, 10.0))
    (radius, bands), = one["faces"][0]["ground"]
    assert radius == pytest.approx(10.0)
    # out to 20 mm from its rim: a whole ring of ground; and all of it together is no more than the plate
    near = sum(a for d, a in bands if d < 20.0)
    edge = max(d for d, _a in bands if d < 20.0)
    assert near == pytest.approx(math.pi * (30.0 ** 2 - 10.0 ** 2), rel=0.35) and edge > 10.0
    assert sum(a for _d, a in bands) <= 1.1 * one["faces"][0]["area"]
    (tmp_path / "two").mkdir()
    _b, _r, two = _inputs(tmp_path / "two", [(85.0, 100.0, 20.0), (115.0, 100.0, 20.0)], (200.0, 200.0, 10.0))
    (_radius, shared), = two["faces"][0]["ground"]
    # (two holes 10 mm apart share the ground between them: together less than twice what one has)
    assert sum(a for d, a in shared if d < 20.0) < 1.9 * near


def test_what_the_sizes_lay_is_counted_on_that_ground():
    face = {"width": 100.0, "box_width": 100.0, "ground": [[10.0, [[1.0, 200.0], [30.0, 800.0]]]]}
    # 200 mm2 one mm from the hole at 2 + 0.3 x 1 mm, 800 mm2 past where the size is the face's again
    n = SCN.laid([10_000.0], [face], [{"size_mm": 10.0}], lambda _r, _row: 2.0, 1.3)
    assert n == pytest.approx(200.0 / 2.3 ** 2 + 9_800.0 / 100.0)
    # an arc no finer than its face lays nothing more; a strip narrower than its size takes one element across
    assert SCN.laid([10_000.0], [face], [{"size_mm": 10.0}], lambda _r, _row: 10.0, 1.3) == pytest.approx(100.0)
    strip = {"width": 5.0, "box_width": 5.0, "ground": []}
    assert SCN.laid([500.0], [strip], [{"size_mm": 10.0}], lambda _r, _row: 10.0, 1.3) == pytest.approx(10.0)


def test_a_part_with_many_holes_is_planned_with_the_rings_round_them(web):
    from meshpipeline.engines.gmsh import shell_adapter as SA

    _b, _r, inputs = web
    rules = SA.planned_elements(inputs)["elements"]
    areas = sum(f["area"] / r["size_mm"] ** 2 for f, r in zip(inputs["faces"], inputs["rows"], strict=True))
    # (it builds about 2,690; its areas alone said 292)
    assert areas < 400 and 2_100 < rules < 3_200


def test_a_count_is_one_size_for_the_card_and_for_the_mesh(web):
    from meshpipeline.engines.gmsh import shell_adapter as SA

    _b, _r, inputs = web
    target = {"elements": 4_000, "mode": "about"}
    got = SA.size_for_count(inputs, target=target)
    assert got["planned"] == pytest.approx(4_000, rel=0.03) and got["end"] is None and 9.0 < got["size_mm"] < 16.0
    # the card says that very count, and typing that very size plans the same
    assert SA.planned_elements(inputs, target=target)["elements"] == got["planned"]
    typed = SA.planned_elements(inputs, requirements={"sizes": {"global_mm": got["size_mm"]}})
    assert typed["elements"] == pytest.approx(got["planned"], rel=0.01)
    # a first mesh that built a tenth more than planned: the size goes up for it
    assert SA.size_for_count(inputs, target=target, correction=1.1)["size_mm"] > got["size_mm"]


def test_a_count_under_what_the_holes_take_says_so_and_keeps_the_rings(web):
    from meshpipeline.engines.gmsh import shell_adapter as SA

    _b, _r, inputs = web
    got = SA.size_for_count(inputs, target={"elements": 300, "mode": "about"})
    assert got["end"] == "coarsest" and got["planned"] > 600 and got["coarser"]
    said = P.count_words({**got, "built": 1_338})
    assert said.startswith("Not met: you asked for about 300 elements and the mesh has 1,338") and "holes" in said


def test_a_bound_our_sizes_already_meet_leaves_them_alone_and_a_bound_they_miss_does_not(web):
    from meshpipeline.engines.gmsh import shell_adapter as SA

    _b, _r, inputs = web
    kept = SA.size_for_count(inputs, target={"elements": 9_000, "mode": "at_most"})
    assert kept["kept_rules"] and "size_mm" not in kept
    assert "already met" in P.count_words({**kept, "built": 2_700})
    # (planned inside the bound and built past it: never "already met")
    assert P.count_words({**kept, "built": 9_400}).startswith("Not met: you asked for at most 9,000")
    assert SA.size_for_count(inputs, target={"elements": 9_000, "mode": "at_least"})["size_mm"] > 0
    assert SA.size_for_count(inputs, target=None) is None and SA.size_for_count(inputs, target={"unread": True}) is None


def test_the_count_asked_is_built_with_the_rings_round_the_bolt_holes(tmp_path):
    import json

    from meshpipeline.cad import midsurface as ms
    from meshpipeline.engines import shell_structure as SS
    from meshpipeline.engines.gmsh import shell_adapter as SA

    brep, rec, inputs = _inputs(tmp_path, [(80.0 * k, 75.0, 17.5) for k in (1, 2, 3, 4)], (400.0, 150.0, 10.0))
    (tmp_path / ms.RECORD_FILE).write_text(json.dumps(rec))
    target = {"elements": 600, "mode": "about"}
    mesh, applied = SA.mesh_run(tmp_path, target=target, surface=brep)
    t = applied["target"]
    assert P.count_met(mesh.n_elements, target) and t["built"] == mesh.n_elements and applied["quality"]["valid"]
    assert t["size_mm"] and "requirements" not in applied
    assert SA.planned_elements(inputs, target=target)["elements"] == pytest.approx(600, rel=0.03)
    rings = [h["rings"] for h in SS.holes(mesh) if abs(h["diameter_mm"] - 17.5) < 0.2]
    assert len(rings) == 4 and min(rings) >= 1


def test_the_longest_edge_typed_holds_the_size_typed():
    # (a bracket asked 10 mm with a longest edge of 12: planned at 12 / MAX_MARGIN, and no larger)
    from meshpipeline.engines import shell_requirements as SR

    req = {"sizes": {"global_mm": 10.0, "max_edge_mm": 15.0}}
    assert SR.typed_size(req) == pytest.approx(10.0 * SR.SET_OVER_TYPED)
    held = {"sizes": {"global_mm": 10.0, "max_edge_mm": 12.0}}
    assert SR.typed_size(held) == pytest.approx(12.0 / SR.MAX_MARGIN)
    loose = {**held, "rows": [{"field": "max_edge", "strictness": "flexible"}]}
    assert SR.typed_size(loose) == pytest.approx(10.0 * SR.SET_OVER_TYPED) and SR.typed_size({"sizes": {}}) is None


def test_a_large_holes_ring_is_not_given_up_for_a_mesh_without_it(monkeypatch):
    # (three 14 mm holes in a row in a tube's side at 1.9 mm: past the washer limit, so not named bolt holes; two rings
    # round each in one mesh, none in the mesh that was kept for its rows. A plate's lone hole the same way)
    from meshpipeline.engines import shell_structure as SS
    from meshpipeline.engines.gmsh import shell_adapter as SA

    at = [[0.0, 16.5, z] for z in (72.5, 145.0, 217.5)]
    lines = [{"at_mm": a, "diameter_mm": 14.0, "washer": True} for a in at]
    monkeypatch.setattr(SS, "holes", lambda m: [{"centre": a, "rings": m} for a in at])
    pair = [(2, {"quality": {"structure": {"hole_list": lines}}}), (0, {"quality": {"structure": {}}})]
    assert SA._bolts_short(pair) == [0, 3]


def _run_twice(tmp_path, monkeypatch, asked, built, *, places=None, second=None, rings=(0, 0)):
    """mesh_run with meshes of the sizes in `built` (mm, 10 asked; for a count, their elements, 1,000 asked): what it kept,
    and the requirements each mesh was made with. `second`: what the second one raises; `rings`: the bolt holes
    short of rings in each."""
    from meshpipeline.engines import shell_requirements as SR
    from meshpipeline.engines.gmsh import shell_adapter as SA

    made: list = []

    def mesh_shell(_brep, _rec, *, mm_per_unit, requirements=None):
        made.append(requirements or {})
        if len(made) == 2 and second is not None:
            raise second
        got = built[len(made) - 1]
        row = {"field": "global", "measured": got, "met": abs(got - 10.0) <= 1.0, "delivered": f"elements are about {got} mm"}
        return (SimpleNamespace(n_elements=got if asked == "a count" else 100, notes=[]),
                {"sizing": {} if asked == "a count" else {"global_mm": 10.0}, "quality": {}, "requirements": {"rows": [row]}})

    monkeypatch.setattr(SA, "mesh_shell", mesh_shell)
    monkeypatch.setattr(SA, "CLEAN_MEASURE", False)
    monkeypatch.setattr(SA, "plan_inputs", lambda *_a, **_k: {})
    monkeypatch.setattr(SA, "size_for_count", lambda *_a, correction=1.0, **_k: {
        "asked": 1_000, "mode": "about", "size_mm": 10.0 * correction ** 0.5})
    monkeypatch.setattr(SA, "_judge_figures", lambda _m, _a, _r: {})
    monkeypatch.setattr(SA, "_bolts_short", lambda _pair: [rings[1], rings[0]])
    monkeypatch.setattr(SA, "_asks_short", lambda pair: [{} for _ in pair])
    monkeypatch.setattr(SA, "_judge_asks", lambda a, b: "" if a["bolts_short"] > b["bolts_short"] else None)
    req = {"sizes": {"global_mm": 10.0}, **({"places": places} if places else {})} if asked == "a size" else None
    target = {"elements": 1_000, "mode": "about"} if asked == "a count" else None
    mesh, applied = SA.mesh_run(tmp_path, surface=tmp_path / "x.brep", record={}, requirements=req, target=target)
    assert all(bool(r.get(SR.AGAIN)) is (n > 0) for n, r in enumerate(made))
    return mesh, applied, made


@pytest.mark.parametrize(("asked", "built"), [("a size", [14.0, 10.4]), ("a count", [510, 960])])
def test_a_first_mesh_that_misses_its_size_or_count_is_made_once_more_and_told(tmp_path, monkeypatch, asked, built):
    # (Areen's ruling: a size or a count far off is corrected once, and said)
    mesh, applied, made = _run_twice(tmp_path, monkeypatch, asked, built)
    assert len(made) == 2 and len(mesh.notes) == 1
    was, now = ("elements of about 14 mm where 10 mm", "elements of about 10.4 mm now") if asked == "a size" else (
        "510 elements where 1,000 elements", "960 elements now")
    assert was in mesh.notes[0] and "made once more" in mesh.notes[0] and mesh.notes[0].endswith(now)
    if asked == "a count":
        assert applied["target"]["built"] == 960 and applied["target"]["corrected"] == pytest.approx(0.51 ** 0.5, abs=1e-3)
    else:                                       # (half the way: the whole of it overshot)
        assert made[1]["size_aim"] == pytest.approx((10.0 / 14.0) ** 0.5)


def test_there_is_never_a_third_mesh_and_the_nearer_of_the_two_stays(tmp_path, monkeypatch):
    mesh, applied, made = _run_twice(tmp_path, monkeypatch, "a size", [14.0, 12.0])
    assert len(made) == 2 and applied["requirements"]["rows"][0]["measured"] == 12.0       # (nearer, and still a miss)
    assert applied["requirements"]["rows"][0]["met"] is False
    mesh, applied, made = _run_twice(tmp_path, monkeypatch, "a size", [12.0, 7.0])
    assert len(made) == 2 and applied["requirements"]["rows"][0]["measured"] == 12.0
    assert mesh.notes[0].endswith("that one had elements of about 7 mm, so the first stays")


def test_a_nearer_mesh_that_loses_bolt_rings_is_not_kept_and_the_miss_says_why(tmp_path, monkeypatch):
    # (a plate with four bolt holes in a row asked 10 mm: 12.2 mm with two rings round each, 9.3 mm with fewer)
    _mesh, applied, made = _run_twice(tmp_path, monkeypatch, "a size", [12.2, 9.3], rings=[0, 2])
    row = applied["requirements"]["rows"][0]
    assert len(made) == 2 and row["measured"] == 12.2 and row["met"] is False
    assert row["delivered"].endswith("a mesh with elements of about 9.3 mm was made too but fewer rings of elements round the "
                                     "bolt holes, so this one stays")


def test_a_second_mesh_that_stops_leaves_the_first(tmp_path, monkeypatch):
    from meshpipeline.engines import shell_spot as SPOT

    mesh, applied, made = _run_twice(tmp_path, monkeypatch, "a size", [14.0], second=SPOT.Aside("a face"))
    assert len(made) == 2 and applied["requirements"]["rows"][0]["measured"] == 14.0
    assert mesh.notes[0].endswith("that one could not be finished, so the first stays") and SPOT.BESIDE == [False]


@pytest.mark.parametrize("hand", ["an answer at a stop", "a build before it", "a size in a place", "met"])
def test_a_mesh_that_is_met_or_that_opus_has_a_hand_in_is_never_made_again(tmp_path, monkeypatch, hand):
    # (22 Dec, sh2_x: the second mesh for the size was made from nothing, and lost what Opus had mended in the first)
    from meshpipeline.engines import shell_spot as SPOT

    monkeypatch.setitem(SPOT.STATE, "tries", [{"how": "again"}] if hand == "an answer at a stop" else [])
    monkeypatch.setattr(SPOT, "TOUCHED", [hand == "a build before it"])
    mesh, applied, made = _run_twice(tmp_path, monkeypatch, "a size", [10.5 if hand == "met" else 14.0],
                                     places=[{"ask": "size"}] if hand == "a size in a place" else None)
    assert len(made) == 1 and mesh.notes == []
    assert applied["requirements"]["rows"][0]["met"] is (hand == "met")


def test_a_size_the_longest_edge_holds_is_not_built_twice(tmp_path, monkeypatch):
    # (a bracket asked 10 mm with a longest edge of 15: planned at 10.9, then at 11.54 = 15 / 1.3, and no larger)
    from meshpipeline.engines import shell_requirements as SR

    req = {"sizes": {"global_mm": 10.0, "max_edge_mm": 15.0}}
    assert SR.typed_size(req) == pytest.approx(10.0 * SR.SET_OVER_TYPED)
    assert SR.typed_size({**req, SR.SIZE_AIM: 1.15}) == SR.typed_size({**req, SR.SIZE_AIM: 1.4}) == pytest.approx(15.0 / SR.MAX_MARGIN)
    loose = {**req, "rows": [{"field": "max_edge", "strictness": "flexible"}], SR.SIZE_AIM: 1.4}
    assert SR.typed_size(loose) == pytest.approx(14.0 * SR.SET_OVER_TYPED)
