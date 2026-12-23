"""INT-tmp41: a fluid region that is plainly not the part's inside is delivered, never as a clean mesh.

Synthetic shapes only: a hollow box whose meshed fluid is two tiny discs, a fluid equal to a solid body, an opening lid
far smaller than its mark, two openings in separate spaces, a short reducer ring (a real flow, never flagged for being
short), and a good passage."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from meshpipeline.contracts import decision_record as dr
from meshpipeline.engines import verdict_limits as VL
from meshpipeline.engines.bodyfit import region_sanity as RS
from meshpipeline.engines.workspace_facts import REGION_FILE, region_problems


def box(lo, hi, *, inward: bool = False) -> np.ndarray:
    """The 12 triangles of an axis box, wound outward (or inward: a cavity's wall seen from the solid)."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    p = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], float)
    q = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    t = []
    for a, b, c, d in q:
        t += [(a, b, c), (a, c, d)]
    T = p[np.asarray(t)]
    return T[:, ::-1] if inward else T


def vol(T) -> float:
    a, b, c = T[:, 0], T[:, 1], T[:, 2]
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6.0


def disc_m3(d_m: float, t_m: float) -> float:
    return math.pi * d_m * d_m / 4.0 * t_m


ROLES = {"inlet": "inlet", "outlet": "outlet"}


def test_a_box_cavity_with_two_tiny_discs_meshed_is_flagged() -> None:
    # a closed hollow box, 100 mm outside, 6 mm walls: the inside map reads the space within its skin
    skin = np.concatenate([box((0, 0, 0), (0.1, 0.1, 0.1)), box((0.006, 0.006, 0.006), (0.094, 0.094, 0.094),
                                                                  inward=True)])
    from meshpipeline.cad.inside_space import read_inside_or_none
    from meshpipeline.cad.open_ends import surface
    imap = read_inside_or_none(surface(skin))
    assert imap is not None
    inside = imap.enclosed_volume + sum(p.volume for p in imap.passages())
    assert inside == pytest.approx(1e-3, rel=0.2)
    # the fluid meshed: a 20 mm disc 3 mm thick under each opening, each its own piece
    lid = math.pi * 0.02 ** 2 / 4.0
    facts = {"fluid_m3": 2 * disc_m3(0.02, 0.003), "part_inside_m3": inside, "input_kind": "body-surface",
             "lids_m2": {"inlet": lid, "outlet": lid}, "marks_m2": {"inlet": lid, "outlet": lid},
             "spaces": [["inlet"], ["outlet"]], "roles": ROLES,
             "wall_m2": 2 * (lid + math.pi * 0.02 * 0.003)}
    got = {p["code"]: p for p in RS.judge(facts)}
    assert {"few_percent", "not_joined"} <= set(got)
    assert got["few_percent"]["words"].startswith("The fluid meshed is only 0.2")
    assert "check the openings" in got["few_percent"]["words"]
    assert all(p["rule"] == RS.RULE_REGION_SANITY == "INT-tmp41" for p in got.values())


def _hollow_block(side: float, cavity: float) -> np.ndarray:
    """A block of `side` with a square cavity of `cavity` across it, closed all round, as a part's skin (metres)."""
    lo = (side - cavity) / 2.0
    return np.concatenate([box((0, 0, 0), (side,) * 3), box((lo,) * 3, (lo + cavity,) * 3, inward=True)])


def _checked(ws, skin: np.ndarray, fluid: np.ndarray, kind: str = "body-surface") -> list[str]:
    """The region check on a run's own files: the part's skin and the closed boundary of the fluid about to be meshed."""
    from meshpipeline.cad.stl_io import _write_solid, write_stl_binary
    from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
    ws.mkdir(parents=True, exist_ok=True)
    write_stl_binary(ws / "input.stl", skin)
    with (ws / FLUID_BOUNDARY).open("w", encoding="utf-8") as fh:
        _write_solid(fh, "wall", [tuple(map(tuple, t)) for t in fluid.tolist()])
    out = RS.check(ws, {"input_kind": kind}, {"openings": {}, "roles": ROLES, "stls": {}, "wall_bounds_fluid": True},
                   {"ok": True, "triangle_wall": True, "volume_m3": vol(fluid)})
    return [p["code"] for p in out["problems"]]


def test_the_space_in_a_part_is_never_its_material_whatever_their_volumes(tmp_path) -> None:
    # a cavity that holds just what the block round it does (23 Dec, a valve: 57.9 cm3 of air, one body of 59.6 cm3)
    side = 0.1
    cavity = side * 0.5 ** (1.0 / 3.0)
    lo = (side - cavity) / 2.0
    air = box((lo,) * 3, (lo + cavity,) * 3)
    skin = _hollow_block(side, cavity)
    assert vol(air) == pytest.approx(vol(skin))
    assert _checked(tmp_path, skin, air) == []
    # ...nor beside a loose body of just its volume
    assert _checked(tmp_path, np.concatenate([skin, air + np.array([0.3, 0, 0])]), air) == []


def test_a_fluid_that_is_the_parts_material_is_found_whatever_its_volume(tmp_path) -> None:
    skin = _hollow_block(0.1, 0.05)
    # the block's own metal, and a corner of it no body of the part has the volume of
    assert _checked(tmp_path / "metal", skin, skin) == ["is_a_body"]
    assert _checked(tmp_path / "corner", skin, box((0.001,) * 3, (0.024, 0.099, 0.099))) == ["is_a_body"]
    # two bodies that share a face are both material
    two = np.concatenate([box((0, 0, 0), (0.1, 0.1, 0.1)), box((0.1, 0, 0), (0.2, 0.1, 0.1))])
    assert _checked(tmp_path / "two", two, box((0.05, 0.01, 0.01), (0.15, 0.09, 0.09))) == ["is_a_body"]
    # a fluid domain IS its body, as declared, and an open piece is no body
    assert _checked(tmp_path / "domain", skin, skin, "fluid-domain") == []
    assert RS.in_material(box((0.2,) * 3, (0.4,) * 3), box((0, 0, 0), (1, 1, 1))[:-2]) is None


def test_how_much_of_the_fluid_is_material_is_measured_at_places_in_it() -> None:
    block = box((0, 0, 0), (0.1, 0.1, 0.1))
    assert RS.in_material(box((0.05, 0.01, 0.01), (0.25, 0.09, 0.09)), block) == pytest.approx(0.25, abs=0.06)
    assert RS.in_material(box((0.2, 0, 0), (0.3, 0.1, 0.1)), block) == 0.0


def test_an_opening_lid_far_smaller_than_its_mark_is_flagged() -> None:
    mark = RS.mark_area_m2({"name": "inlet", "diameter_mm": 40.0})
    assert mark is not None and mark == pytest.approx(math.pi * 0.04 ** 2 / 4.0)
    assert RS.mark_area_m2({"width_mm": 10.0, "height_mm": 4.0}) == pytest.approx(40e-6)
    assert RS.mark_area_m2({"area_mm2": 12.0}) == pytest.approx(12e-6)
    assert RS.mark_area_m2({"name": "wall"}) is None
    small = math.pi * 0.005 ** 2 / 4.0               # a 5 mm bolt hole beside the 40 mm port marked
    facts = {"lids_m2": {"inlet": small, "outlet": mark}, "marks_m2": {"inlet": mark, "outlet": mark}}
    got = RS.judge(facts)
    assert [p["code"] for p in got] == ["patch_small"]
    assert got[0]["openings"] == ["inlet"]
    assert "1.6% of the size you marked" in got[0]["words"]
    # a lid larger than its mark (a mark in another unit) is not this check's
    assert RS.judge({"lids_m2": {"inlet": 10 * mark}, "marks_m2": {"inlet": mark}}) == []


def test_two_openings_in_separate_spaces_are_flagged_but_fed_spaces_pass() -> None:
    got = RS.judge({"spaces": [["inlet"], ["outlet"]], "roles": ROLES})
    assert [p["code"] for p in got] == ["not_joined"]
    assert "2 separate pieces" in got[0]["words"] and "only inlet" in got[0]["words"]
    # INS-53's separate spaces, each with an inlet and an outlet of its own, are two flows: no problem
    roles = {**ROLES, "inlet_2": "inlet", "outlet_2": "outlet"}
    assert RS.judge({"spaces": [["inlet", "outlet"], ["inlet_2", "outlet_2"]], "roles": roles}) == []


def test_a_short_ring_passage_is_not_flagged_for_being_short() -> None:
    # a reducer ring 12 mm long, 35 mm in and 27 mm out: a real flow, though its openings outweigh its wall
    d1, d2, L = 0.035, 0.027, 0.012
    lids = {"inlet": math.pi * d1 * d1 / 4.0, "outlet": math.pi * d2 * d2 / 4.0}
    wall = math.pi * (d1 + d2) / 2.0 * L
    assert sum(lids.values()) > wall
    metal = math.pi * ((d1 + 0.004) ** 2 - d1 ** 2) / 4.0 * L
    fluid = math.pi * ((d1 + d2) / 2.0) ** 2 / 4.0 * L
    got = RS.judge({"lids_m2": lids, "marks_m2": dict(lids), "wall_m2": wall, "fluid_m3": fluid,
                    "part_inside_m3": fluid + metal, "in_material": 0.02, "input_kind": "body-surface",
                    "spaces": [], "roles": ROLES})
    assert got == []


def test_a_good_passage_passes() -> None:
    # a 20 mm square duct 200 mm long in 5 mm walls: fluid, its wall and its two lids
    d, L, w = 0.02, 0.2, 0.005
    lid = d * d
    metal = ((d + 2 * w) ** 2 - d * d) * L
    facts = {"fluid_m3": d * d * L, "wall_m2": 4 * d * L, "part_inside_m3": metal + d * d * L,
             "in_material": 0.0, "input_kind": "body-surface", "lids_m2": {"inlet": lid, "outlet": lid},
             "marks_m2": {"inlet": 0.95 * lid, "outlet": 1.05 * lid}, "spaces": [], "roles": ROLES}
    assert RS.judge(facts) == []
    assert RS.headline([]) == ""


def test_the_problem_reaches_the_verdict_first_and_never_as_a_pass(tmp_path) -> None:
    ws = tmp_path
    rec = {"openings": {}, "roles": ROLES, "stls": {}}
    fluid = {"ok": True, "spaces": [{"openings": ["inlet"], "volume_m3": 1e-6},
                                    {"openings": ["outlet"], "volume_m3": 1e-6}]}
    out = RS.check(ws, {"input_kind": "body-surface"}, rec, fluid)
    assert out["words"].startswith("The fluid meshed is 2 separate pieces")
    assert "choices" not in out and "way_forward" not in out         # wave 5 (cfd R1): Opus tells it, no fixed click
    assert json.loads((ws / REGION_FILE).read_text())["problems"][0]["code"] == "not_joined"
    q = region_problems(ws)
    assert q["region_not_inside"] == ["not_joined"]
    inputs = VL.inputs_for(engine="bodyfit", topology="internal", manifest={"quality": q}, valid=True)
    first = inputs["limits"][0]
    assert first["key"] == "region_is_inside" and first["rule"] == "INT-tmp41"
    assert VL.words(first).startswith("The fluid meshed is 2 separate pieces")
    assert not first.get("choices")
    assert dr.verdict(inputs) == (dr.OUTCOME_CONCERNS, dr.VER_CONCERNS)
    # no fixed way forward rides on the quality record, so the delivered run offers no code-made click
    assert "region_way" not in q and "region_choices" not in q
    # a region with no problem writes no row
    RS.check(ws, {}, {"openings": {}, "roles": ROLES, "stls": {}}, {"ok": True})
    assert region_problems(ws) == {}
    assert VL.region_inside_row({}) is None
