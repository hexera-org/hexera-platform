# Responsibility: A build that failed is never run again with the same commands on the same part, in any turn: Opus is told "already tried, same failure"; and a failure that reads the same as an earlier one with other commands is said as such.
# Boundaries: pure rules on build records, plus one recorded-reply session on a synthetic part whose route always fails (no mesher run).
# Collaborates with: meshpipeline.engineer.session, tests/unit/engineer/recorded.py, tests/unit/engineer/synthetic_parts.py.
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.engineer import session as S
from meshpipeline.engineer.routes.base import BuildResult

PLC = "RuntimeError: PLC Error:  A segment and a facet intersect at point (12.5, -3, 0.25)"


def _rec(ok, controls, error="", part="/p/a.step", engine="gmsh", turn=0):
    return {"ok": ok, "controls": controls, "error": error, "part": part, "engine": engine, "turn": turn}


SIZE2 = [{"id": "C1", "op": "set_size", "where": ["all"], "size_mm": 2.0}]
SIZE3 = [{"id": "C1", "op": "set_size", "where": ["all"], "size_mm": 3.0}]


def test_the_same_failed_commands_on_the_same_part_are_found_in_any_turn():
    builds = {"b1": _rec(False, SIZE2, PLC, turn=0), "b2": _rec(True, SIZE3, turn=0)}
    # another id, another note: the same commands
    again = [{"id": "C7", "op": "set_size", "where": ["all"], "size_mm": 2.0, "note": "retry"}]
    assert S._failed_before(builds, "gmsh", again, "/p/a.step")[0] == "b1"
    # a build that made a mesh is never matched here; other commands, engine or part are a new try
    assert S._failed_before(builds, "gmsh", SIZE3, "/p/a.step") is None
    assert S._failed_before(builds, "gmsh", [], "/p/a.step") is None
    assert S._failed_before(builds, "hexcore", SIZE2, "/p/a.step") is None
    assert S._failed_before(builds, "gmsh", SIZE2, "/p/repaired.step") is None
    # a build stopped from outside (a stall on a busy machine) says nothing about its commands
    stalled = "it made no progress for a long stretch (nothing new in its log or folder), so it was stopped: x"
    assert S._failed_before({"b1": _rec(False, SIZE2, stalled)}, "gmsh", SIZE2, "/p/a.step") is None
    # an older record that never said its part is taken as this part
    assert S._failed_before({"b1": {**_rec(False, SIZE2, PLC), "part": None}}, "gmsh", SIZE2, "/p/a.step")


def test_the_same_failure_reads_the_same_at_another_size():
    other = "RuntimeError: PLC Error:  A segment and a facet intersect at point (1.0e+02, 7, -0.5)"
    assert S._failure_kind(PLC) == S._failure_kind(other)
    assert S._failure_kind(PLC) != S._failure_kind("RuntimeError: gmsh made no volume elements")
    builds = {"b1": _rec(False, SIZE2, PLC), "b2": _rec(False, SIZE3, "RuntimeError: gmsh made no volume elements")}
    assert S._same_failure(builds, "gmsh", _rec(False, SIZE3 + [{"op": "set_order", "order": 1}], other)) == ["b1"]
    assert S._same_failure(builds, "gmsh", _rec(False, SIZE3, other, part="/p/other.step")) == []


gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")


@gmsh_needed
def test_a_failed_build_is_not_run_again_in_the_next_turn(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes, decide, derived, session

    cad = SP.two_blocks(tmp_path)
    line = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
            "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 10}
    size = ("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("asked 6 mm")}})
    plan = ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [line]})
    eng = Recorded([
        reply(size, plan, ("build", {})),
        reply(decide("deliver", "it failed"), ("report", {"message": "The build failed: PLC error."})),
        # the next turn: the same commands again (the ASM9 run's repeat)
        reply(plan, ("build", {})),
    ], when_empty=reply(decide("deliver", "it fails"), ("report", {"message": "It fails the same way."})))
    s = session(tmp_path, cad, eng, checker_passes())
    route = s.routes["gmsh"]
    ran: list[tuple[str, set[str]]] = []

    def failing(run_dir, build_id, controls, **_kw):
        ran.append((build_id, S._effective(controls)))
        return BuildResult(build_id=build_id, ok=False, seconds=0.1, engine="gmsh", error=PLC)

    route.build = failing
    asyncio.run(s.turn("blocks about 6 mm"))
    asyncio.run(s.turn("try it again"))
    # turn 1: Opus's b1 fails; the plain safety mesh would carry the very same settings, so it is not run; turn 2:
    # Opus's same commands are refused - nothing ran twice
    assert [b for b, _c in ran] == ["b1"]
    said = json.dumps([m for r in eng.requests for m in r[0] if m.get("role") == "tool"])
    assert "already tried, same failure" in said and "built as b1" in said


def test_a_build_that_stopped_at_a_spot_does_not_count_against_one_that_gets_itself_through():
    builds = {"b1": _rec(False, SIZE2, "stopped at one spot: the surface mesh crosses itself at F1")}
    assert S._failed_before(builds, "gmsh", SIZE2, "/p/a.step")[0] == "b1"          # Opus's own repeat: still refused
    assert S._failed_before(builds, "gmsh", SIZE2, "/p/a.step", asked=frozenset({"b1"})) is None
    builds["b2"] = _rec(False, SIZE2, PLC)
    assert S._failed_before(builds, "gmsh", SIZE2, "/p/a.step", asked=frozenset({"b1"}))[0] == "b2"


@gmsh_needed
def test_the_safety_mesh_runs_once_after_a_stop_at_a_spot_and_gets_itself_through(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes, decide, derived, session

    line = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
            "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 10}
    size = ("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("asked 6 mm")}})
    plan = ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [line]})
    eng = Recorded([reply(size, plan, ("build", {}))],
                   when_empty=reply(decide("deliver", "it failed"), ("report", {"message": "It fails."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes())
    route = s.routes["gmsh"]
    ran: list[tuple[str, bool]] = []

    def stops(run_dir, build_id, controls, **_kw):
        ran.append((build_id, route.spots))
        folder = run_dir / "builds" / build_id
        folder.mkdir(parents=True, exist_ok=True)
        if route.spots:
            (folder / "spot.json").write_text(json.dumps({"kind": "crossing", "why": "it crosses itself at F1"}))
        return BuildResult(build_id=build_id, ok=False, seconds=0.1, engine="gmsh",
                           error="stopped at one spot: it crosses itself at F1" if route.spots else PLC)

    route.build = stops
    asyncio.run(s.turn("blocks about 6 mm"))
    assert ran == [("b1", True), ("b2", False)]
    asyncio.run(s.turn("and now?"))
    assert ran == [("b1", True), ("b2", False)]                                # the safety mesh failed: not run again
