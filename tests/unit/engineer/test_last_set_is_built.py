# Responsibility: Verify that a run builds what the card shows when a setting was set more than once (22 Dec: a face's size
#   made coarser on the card was built at its old finer one): the last command on the same places is the only one a mesher
#   is given, on every mesher; a place's own stands beside the whole part's whichever came last; and Opus is told what a
#   command it set again no longer has.
# Boundaries: the routes' own command code (test_settable_is_what_the_routes_do's), the FEA solid meshed by gmsh on a small
#   plate, and the engineer's real session with its build recorded. No flow mesh is made.
from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("gmsh")

from tests.engine_workspaces import with_flow_set  # noqa: E402
from tests.unit.engineer import synthetic_parts as SP  # noqa: E402
from tests.unit.engineer.recorded import Recorded, checker_passes, decide, derived, reply, session  # noqa: E402
from tests.unit.engineer.test_settable_is_what_the_routes_do import FLOWS, RUN, plate  # noqa: E402, F401

from meshpipeline.application import card_form as CF  # noqa: E402
from meshpipeline.engineer import controls as CTL  # noqa: E402
from meshpipeline.engineer.routes.base import BuildResult  # noqa: E402

ALL, F1 = ["all"], ["F1"]
RAMP = {"op": "graded_size", "from": F1, "far_mm": 3.0, "over_mm": 10.0}
LAYERS = {"op": "layers", "where": ALL, "count": 3}


def size(where, mm):
    return {"op": "size", "where": where, "size_mm": mm}


def refine(where, **more):
    return {"op": "auto_refinement", "on": True, "where": where, **more}


#: set first -> set again: only the second is on the card
AGAIN = [
    (size(ALL, 2.0), size(ALL, 5.0)), (size(F1, 0.7), size(F1, 1.5)), ({**LAYERS, "first_mm": 0.07}, LAYERS),
    ({**RAMP, "near_mm": 0.7}, {**RAMP, "near_mm": 1.5}), (refine(ALL, points_per_circle=60), refine(ALL)),
    ({"op": "quality_limits", "max_non_ortho": 55.0}, {"op": "quality_limits", "max_growth": 1.12}),
    ({"op": "domain", "unit": "lengths", "upstream": 4.0}, {"op": "domain", "unit": "lengths", "downstream": 9.0}),
    ({"op": "flow", "direction": "+y"}, {"op": "flow", "direction": "+x"}),
    ({"op": "ground", "up": "+z", "on": True}, {"op": "ground", "up": "+z", "on": False}),
    ({"op": "growth", "rate": 1.1}, {"op": "growth", "rate": 1.3})]


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items() if k not in ("id", "_limits_id")}
    return [_plain(v) for v in x] if isinstance(x, list | tuple) else x


@pytest.mark.parametrize("mesher", FLOWS, ids="-".join)
def test_a_flow_mesher_makes_what_was_set_last_alone(mesher, tmp_path, monkeypatch):
    wrong, whole = [], with_flow_set if mesher[1] == "external" else list
    for first, second in AGAIN:
        both = [{"id": "C1", **first}, {"id": "C2", **second}]
        assert CF.effective(both) == [both[1]]                        # (what the card shows)
        got = _plain(RUN[mesher](whole(CTL.in_force(both)), tmp_path, monkeypatch)[0])
        if got != _plain(RUN[mesher](whole([both[1]]), tmp_path, monkeypatch)[0]):
            wrong.append(second)
    assert not wrong, wrong


def test_an_fea_solid_makes_what_the_card_says_whatever_was_set_before(plate):  # noqa: F811
    base = size(ALL, 3.0)

    def cells(*controls):
        return plate(CTL.in_force([{"id": f"X{i}", **c} for i, c in enumerate(controls)]))[0]["elements"]

    def close(a, b):
        return abs(a / b - 1.0) < 0.05                               # (gmsh's own count drifts a little)
    finer, coarser = cells(base, size(F1, 0.7)), cells(base, size(F1, 1.5))
    assert not close(finer, coarser)
    assert close(cells(base, size(F1, 0.7), size(F1, 1.5)), coarser)
    # (taken out of the group it had a size with)
    assert close(cells(base, size(["F1", "F2"], 0.7), size(["F1", "F2"], 1.5)), cells(base, size(["F1"], 1.5), size(["F2"], 1.5)))
    # a part's own size stands beside the whole part's, whichever was set last
    assert close(cells(size(["P1"], 1.5), base), cells(base, size(["P1"], 1.5)))
    assert not close(cells(size(["P1"], 1.5), base), cells(base))


def test_one_holes_own_circle_count_is_that_holes_alone(plate):  # noqa: F811
    """The card says "Elements round a circle 48" on one hole: the others keep the part's."""
    base = size(ALL, 3.0)
    every = plate([base, refine(ALL, points_per_circle=48)])[0]["elements"]
    none = plate([base])[0]["elements"]
    holes = [f for f in (f"F{i}" for i in range(1, 12))
             if plate([base, refine([f], points_per_circle=48)])[0]["elements"] > none * 1.05]
    one = plate([base, refine(holes[:1], points_per_circle=48)])[0]["elements"]
    assert len(holes) > 1 and one < none + 0.7 * (every - none), (none, one, every, holes)
    # (set on the hole before the whole part: still the hole's own)
    late = plate([refine(holes[:1], points_per_circle=48), base, refine(ALL)])[0]["elements"]
    assert abs(late / one - 1.0) < 0.05, (late, one)


def test_a_mesh_familys_step_divides_what_each_face_has(plate):  # noqa: F811
    """(application/version_service.level_scaled: its command goes beside the plan's own.)"""
    base = size(ALL, 3.0)

    def cells(*controls):
        return plate(CTL.in_force([base, *controls]))[0]["elements"]
    stepped = cells(refine(ALL, level_scale=2.0), refine(ALL, points_per_circle=48, elements_through_thickness=4))
    assert abs(stepped / cells(refine(ALL, points_per_circle=24, elements_through_thickness=2)) - 1.0) < 0.05
    assert stepped < 0.8 * cells(refine(ALL, points_per_circle=48, elements_through_thickness=4))


def test_which_commands_are_the_same_one():
    same = [({"op": "size", "where": ["F2", "F1"], "size_mm": 1.0}, {"op": "size", "where": ["F1", "F2"], "size_mm": 2.0}),
            ({"op": "group", "name": "grip", "faces": ["F1"]}, {"op": "group", "name": "grip", "faces": ["F2"]})]
    two = [({**RAMP, "near_mm": 1.0}, {**RAMP, "near_mm": 1.0, "from": ["F2"]}),
           ({"op": "joints", "how": "bonded"}, {"op": "joints", "how": "contact", "pairs": [["P1", "P2"]]}),
           ({"op": "group", "name": "grip", "faces": ["F1"]}, {"op": "group", "name": "base", "faces": ["F1"]}),
           ({"op": "structured", "faces": ["F1"]}, {"op": "structured", "faces": ["F2"]}),
           ({"op": "mesh_faces_as_one", "faces": ["F1", "F2"]}, {"op": "mesh_faces_as_one", "faces": ["F3", "F4"]}),
           ({"op": "optimise", "method": "netgen"}, {"op": "optimise", "method": "mmg"}),
           ({"op": "fix_spot", "spot": 1, "tool": "a"}, {"op": "fix_spot", "spot": 2, "tool": "a"}),
           # (a mesh family's own size step beside what the plan refines)
           (refine(ALL, level_scale=0.7), refine(ALL, points_per_circle=24))]
    for a, b in same:
        assert CTL.latest([a, b]) == [b] == CF.effective([a, b])
    for a, b in two:
        assert CTL.latest([a, b]) == [a, b] == CTL.in_force([a, b]) == CF.effective([a, b])
    # a place given a size again leaves the group it had one with; the record keeps what each command says
    both = [size(["F1", "F2"], 0.8), size(["F2"], 1.5)]
    assert CTL.in_force(both) == [size(["F1"], 0.8), size(["F2"], 1.5)] and CTL.latest(both) == both


def test_the_build_is_given_the_last_one_and_opus_is_told_what_went(tmp_path):
    line = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
            "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 10}

    def sized(where, mm):
        return ("set_size", {"where": where, "size_mm": mm, "sources": {"size_mm": derived(f"asked {mm:g} mm")}})
    eng = Recorded([reply(
        sized(ALL, 6.0), sized(F1, 0.7), sized(F1, 1.5),
        ("set_automatic_refinement", {"on": True, "points_per_circle": 48, "sources": {"points_per_circle": derived("48 keeps a hole round")}}),
        ("set_automatic_refinement", {"on": True}),
        ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [line]}), ("build", {})),
        reply(decide("deliver", "it failed"), ("report", {"message": "The build failed."}))],
        when_empty=reply(decide("deliver", "it fails"), ("report", {"message": "The build failed."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes())
    ran = []

    def seen(run_dir, build_id, controls, **_kw):
        ran.append(controls)
        return BuildResult(build_id=build_id, ok=False, seconds=0.1, engine="gmsh", error="no mesh")
    s.routes["gmsh"].build = seen
    asyncio.run(s.turn("blocks about 6 mm"))
    assert [(c["op"], c["where"], c.get("size_mm")) for c in ran[0]] == [
        ("size", ALL, 6.0), ("size", F1, 1.5), ("auto_refinement", ALL, None)]
    assert "points_per_circle" not in ran[0][2]
    said = json.dumps([m for r in eng.requests for m in r[0] if m.get("role") == "tool"])
    assert "C2 is gone: C3 is set on the same places" in said
    assert "C4 is gone: C5 is set on the same places, without its points_per_circle 48" in said
