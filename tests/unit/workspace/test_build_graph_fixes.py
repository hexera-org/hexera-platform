# Responsibility: Verify THE FIXES OF THE PIPELINE (application/build_graph_fixes): the step a build stopped at is marked as stopped with
#   one line why, by the build's own record on every route; the fix stands directly under that step and leads back to it, with
#   Opus's words from the moment it starts and what came of it once it ends; the steps not reached yet come after it.
# Boundaries: pure: a stop as each route's own step writes it (engineer/stopped.record), over small traces. How Opus is made to
#   give the words is tests/unit/engineer/test_fix_says_why.py; how the page draws them is tests/ui/test_pipeline_fix_rows.py.
from __future__ import annotations

import pytest
from tests.unit.workspace import build_graph_records as R

from meshpipeline.application import build_graph as BG
from meshpipeline.application import build_graph_fixes as FIX
from meshpipeline.engineer import stopped as ST

WORDS = {"name": "Finer wall at the rib's foot", "wrong": "Two skins of the wall pass through each other at the rib's foot.",
         "why": "Smaller triangles there follow each skin on its own side."}
SIZE = {"id": "C1", "op": "size", "size_mm": 5.0}
WALL = ["wall", "wall_mend"]

#: route -> (engine, the first build's commands, its mesher's steps up to the stop, the step in the route's own words, the raw stop,
#:           the Pipeline's step it is, its one line)
ROUTES = {
    "solid, surface": ("gmsh", [SIZE], ["edges", "surface"], "the surface mesh", {"kind": "crossing", "count": 906}, "surface",
                       "Stopped at the surface mesh: 906 crossing triangles."),
    "solid, volume": ("gmsh", [SIZE], ["edges", "surface", "volume"], "filling the volume", {"kind": "open", "spots": 2}, "volume",
                      "Stopped at filling the volume: 2 places."),
    "solid, whole part": ("gmsh", [SIZE], ["edges", "surface", "volume"], "the mesh of the whole part", {"kind": "cells", "count": 12},
                          "volume", "Stopped at the mesh of the whole part: 12 bad cells."),
    "thin part": ("gmsh", [SIZE, {"id": "C2", "op": "mesh_as", "as": "thin_sheet"}], ["edges", "surface"], "the thin sheet",
                  {"kind": "crash", "count": 3}, "surface", "Stopped at the thin part: 3 faces the mesher stops at."),
    "2D section": ("gmsh", [SIZE, {"id": "C2", "op": "mesh_as", "as": "plane_stress"}], ["edges"], "the 2D section", {"kind": "open"},
                   "surface", "Stopped at the 2D section."),
    "snappy, layers": ("snappy", [SIZE, {"id": "C2", "op": "domain"}, {"id": "C3", "op": "layers"}],
                       ["surface", "background", "castellating", "snapping", "layers"], "adding the wall layers", {"kind": "cells", "count": 40},
                       "layers", "Stopped at adding the wall layers: 40 bad cells."),
    "snappy, snap": ("snappy", [SIZE, {"id": "C2", "op": "domain"}, {"id": "C3", "op": "layers"}],
                     ["surface", "background", "castellating", "snapping"], "moving the wall onto the part", {"kind": "cells", "count": 7},
                     "volume", "Stopped at moving the wall onto the part: 7 bad cells."),
    "hex core, wall": ("hexcore", [SIZE, {"id": "C3", "op": "layers"}], WALL, "the wall surface", {"kind": "crossing", "count": 88},
                       "surface", "Stopped at the wall surface: 88 crossing triangles."),
    "hex core, layers": ("hexcore", [SIZE, {"id": "C3", "op": "layers"}], [*WALL, "cubes", "layers"], "the wall layers", {"kind": "cells", "count": 5},
                         "layers", "Stopped at the wall layers: 5 bad cells."),
    "hex core, cells": ("hexcore", [SIZE, {"id": "C3", "op": "layers"}], [*WALL, "cubes", "layers", "cells", "joining", "checking"],
                        "the finished cells", {"kind": "cells", "count": 4440}, "quality", "Stopped at the finished cells: 4,440 bad cells."),
    "wrap": ("hexcore", [SIZE, {"id": "C2", "op": "wrap"}], ["wrap"], "the wall surface", {"kind": "open", "spots": 1}, "surface",
             "Stopped at the wall surface: 1 place."),
    # (a step of no one part of the mesh: the last thing its mesher did says where it was)
    "no progress": ("hexcore", [SIZE], [*WALL, "cubes"], "a step that came to no result", {"kind": "stalled"}, "volume",
                    "The mesher came to no result here, so it was stopped."),
}
#: everything a mesh goes through, for the build that gets there
WHOLE = {"gmsh": ["edges", "surface", "volume", "optimising"], "snappy": ["surface", "background", "castellating", "snapping", "layers"],
         "hexcore": [*WALL, "cubes", "layers", "cells", "checking"]}


def _build(n: int, engine: str, controls: list, keys: list, **more) -> dict:
    t = 40 + 100 * (n - 1)
    return {"id": f"b{n}", "engine": engine, "ok": True, "started_at": R.at(t), "ended_at": R.at(t + 80), "controls": controls,
            "steps": [{"key": k, "start": R.at(t + 6 * i), "end": R.at(t + 6 * i + 5)} for i, k in enumerate(keys)], **more}


def _stopped(n: int, engine: str, controls: list, keys: list, words: str, raw: dict, **more) -> dict:
    row = _build(n, engine, controls, keys, error="it stopped", **more)
    return {**row, "ok": False, "stop": ST.record(raw, words, row["steps"])}


def _graph(builds: list, status: str = "building", **trace) -> dict:
    row = {"number": 1, "status": status, "started_at": R.iso(0), **({} if status == "building" else {"ended_at": R.iso(900)})}
    return BG.graph_of(row, trace={"builds": builds, "decisions": [], "cad": R.trace()["cad"], "done": status != "building", **trace},
                       events=[], check=R.CHECK, repair=R.REPAIR_OFF)


def _by(g: dict) -> dict:
    return {n["id"]: n for n in g["nodes"]}


def _under(g: dict, step: str) -> list[str]:
    """The fixes that stand directly under a step."""
    ids = [n["id"] for n in g["nodes"]]
    out = []
    for i in ids[ids.index(step) + 1:]:
        if not i.startswith("fix:"):
            break
        out.append(i)
    return out


def _loops(g: dict) -> dict:
    return {e["to"]: e["from"] for e in g["edges"] if e.get("kind") == "loop"}


@pytest.mark.parametrize("route", ROUTES)
def test_the_step_a_build_stopped_at_is_marked_and_its_fix_stands_under_it(route):
    engine, controls, keys, words, raw, step, line = ROUTES[route]
    first = _stopped(1, engine, controls, keys, words, raw)
    fixed = [*controls, {"id": "C9", "op": "fix_wall", "how": "size", "size_mm": 0.5}]
    going = {"build": "b2", "engine": engine, "fix": WORDS, "controls": fixed, "started_at": R.at(140)}

    # it stopped, and Opus is looking at it: that step says so, and what is after it waits
    g = _graph([first])
    by, order = _by(g), [n["id"] for n in g["nodes"]]
    assert by[step]["status"] == "stopped" and by[step]["stopped"] == line, by[step]
    mesh = [s for s in order if s in FIX.STEPS]
    assert [by[s]["status"] for s in mesh[:mesh.index(step)]] == ["done"] * mesh.index(step)
    assert {by[s]["status"] for s in mesh[mesh.index(step) + 1:]} <= {"waiting"}

    # the fix is at work: Opus's words stand there at once, under the step, and nothing is said of what came of it
    g = _graph([first], building=going)
    by = _by(g)
    assert _under(g, step) == ["fix:b2"] and _loops(g) == {"fix:b2": step}
    assert by["fix:b2"]["status"] == "running" and by["fix:b2"]["fix"] == WORDS and by["fix:b2"]["label"] == "Fix 1"
    assert "result" not in by["fix:b2"] and by[step]["status"] == "stopped" and by[step]["stopped"] == line
    assert "failed" not in {n.get("status") for n in g["nodes"]}

    # it did not get through: it stays, as a try that did not help
    again = _stopped(2, engine, fixed, keys, words, raw, fix=WORDS)
    g = _graph([first, again])
    by = _by(g)
    assert _under(g, step) == ["fix:b2"] and by["fix:b2"]["status"] == "tried" and by["fix:b2"]["result"]["state"] == "not_solved"
    assert by["fix:b2"]["result"]["says"] and by[step]["status"] == "stopped"

    # it did: the step is green and the fix says what is gone
    good = _build(2, engine, fixed, WHOLE[engine], fix=WORDS, elements=1000)
    g = _graph([first, good], "passed", delivered="b2")
    by = _by(g)
    assert _under(g, step) == ["fix:b2"] and by["fix:b2"]["status"] == "done" and by["fix:b2"]["result"]["state"] == "solved"
    assert by[step]["status"] == "done" and "stopped" not in by[step] and "failed" not in {n.get("status") for n in g["nodes"]}

    # the run ended there: that step is the red one, and no other
    g = _graph([first, again], "not_delivered")
    by = _by(g)
    assert by[step]["status"] == "failed" and by[step]["stopped"] == line
    assert [s for s in FIX.STEPS if by.get(s, {}).get("status") == "failed"] == [step]


_SHAPE = {"id": "Q3", "says": "every element's scaled Jacobian at least 0.1 (its corner shape, 1 is ideal)", "row": "worst shape", "measured": 0.04,
          "bar": "limit 0.1", "built": "0.04"}
_TURNED = {"id": "Q3", "says": "faces not past 70 degrees non-orthogonality", "measured": 75.7, "bar": "limit 70 degrees", "built": "75.7 degrees"}
#: route -> the check its finished mesh missed, as the run's trace has it, and as the page says it is open
MISSES = {"gmsh": (_SHAPE, {"says": "worst shape", "value": 0.04, "much": "limit 0.1, built 0.04", "name": _SHAPE["says"]}),
          **{e: (_TURNED, {"says": _TURNED["says"], "value": 75.7, "much": "limit 70 degrees, built 75.7 degrees"}) for e in ("snappy", "hexcore")}}


def story(route: str, mended: bool, upto: int = 4) -> dict:
    """The graph of a whole run: a stop, two fixes for it, Opus's review of the mesh they made, one more fix for what it found
    there, and the last word, on that fix's mesh (`mended`) or on the one before it. `upto` 3: while that last fix is at work."""
    engine, controls, keys, words, raw, _step, _line = ROUTES[route]
    miss = MISSES[engine][0]

    def lines(ok: bool) -> list:
        return [{"id": "L1", "says": "5 mm on the walls", "measured": 5.0, "passed": True},
                {**miss, "passed": ok}]
    first, again = _stopped(1, engine, controls, keys, words, raw), _stopped(2, engine, controls, keys, words, raw, fix=WORDS)
    third = _build(3, engine, controls, WHOLE[engine], fix=WORDS, elements=1000, checklist=lines(False),
                   review={"summary": "All but one line passes.", "at": R.at(330)})
    last = _build(4, engine, controls, WHOLE[engine], fix=WORDS, elements=1010, checklist=lines(mended),
                  review={"summary": "The mesh is ready.", "at": R.at(430)} if mended else {})
    more = {"action": "rebuild", "after": "b3", "why": "One place is left, and a small fix there does it.", "at": R.at(335)}
    out = {"action": "deliver", "after": "b4", "build": "b4" if mended else "b3", "why": "It is the best mesh of the run.", "at": R.at(440)}

    if upto == 3:
        return _graph([first, again, third], decisions=[more],
                      building={"build": "b4", "engine": engine, "fix": WORDS, "controls": controls, "started_at": R.at(340)})
    return _graph([first, again, third, last], "passed" if mended else "concerns", decisions=[more, out], delivered=out["build"])


@pytest.mark.parametrize("mended", [True, False], ids=["the last mesh taken", "the one before it taken"])
@pytest.mark.parametrize("route", ROUTES)
def test_the_page_reads_in_the_order_things_happened_and_its_counts_agree(route, mended):
    engine, step = ROUTES[route][0], ROUTES[route][5]
    miss, missed = MISSES[engine]
    g = story(route, mended)
    by, order, taken = _by(g), [n["id"] for n in g["nodes"]], "b4" if mended else "b3"
    # in time: the two fixes under the step they got the build through, the review, the fix it asked for, the last word
    assert _under(g, step) == ["fix:b2", "fix:b3"] and order[-3:] == ["review", "fix:b4", "review:last"], order
    assert _loops(g) == {"fix:b2": step, "fix:b3": step, "fix:b4": "review"}
    assert by["review"]["decision"]["action"] == "rebuild" and by["review:last"]["decision"]["action"] == "deliver"
    assert by["review"]["mesh"] == "Fix 2"
    assert by["review"]["open"] == [missed]
    # one count: Quality's, the last word's, the last fix's, the status's
    judged = [c for c in by["quality"]["checks"] if "passed" in c]
    count = {"passed": sum(c["passed"] for c in judged), "of": sum(c["of"] for c in judged)}
    assert by["review:last"]["handed"] == count and (count["passed"] == count["of"]) is mended
    assert by["quality"]["mesh"] == by["review:last"]["mesh"] == ("Fix 3" if mended else "Fix 2")
    assert by["quality"]["build"] == by["review:last"]["build"] == taken
    came = by["fix:b4"]["result"]
    assert came["state"] == ("solved" if mended else "not_solved") and by["fix:b4"]["status"] == ("done" if mended else "tried")
    assert by["review:last"].get("open", []) == ([] if mended else [missed])
    assert came["says"].endswith("An earlier mesh was handed over.") is not mended
    assert mended or f"{miss['bar']}, still {miss['built']}. An earlier" in came["says"]
    # and its panel says the same: the mesh handed over last, with that decision
    rounds = by["review:last"]["detail"]["rounds"]
    assert [r["name"] for r in rounds] == (["Fix 3"] if mended else ["Fix 3", "Fix 2"])
    assert [r["name"] for r in rounds if (r.get("decided") or {}).get("action")] == [rounds[-1]["name"]]
    assert rounds[-1]["decided"]["action"] == "deliver" and "after" not in rounds[-1]
    # the numbers of the other steps are that mesh's too
    assert {n["build"] for n in g["nodes"] if n["id"] in FIX.STEPS} == {taken}

    # while that fix is at work: Quality says what is wrong with the mesh there is, and the last word waits below the fix
    g = story(route, mended, upto=3)
    by, order = _by(g), [n["id"] for n in g["nodes"]]
    assert order[-3:] == ["review", "fix:b4", "review:last"] and by["review:last"]["status"] == "waiting" and by["fix:b4"]["status"] == "running"
    assert by["quality"]["status"] == "stopped" and by["quality"]["build"] == "b3" and "handed" not in by["review:last"]
    assert by["quality"]["stopped"][1:] == f"{missed['says']}: {missed['much']}."[1:]
    assert by["review"]["open"] == [missed]


def test_a_mesh_nobody_judged_that_was_not_taken_is_never_said_to_have_solved_it():
    line = {"id": "Q3", "says": "faces not past 70 degrees non-orthogonality", "measured": 75.67}
    one = _build(1, "hexcore", [SIZE], WHOLE["hexcore"], elements=1000, checklist=[{**line, "passed": False}])
    two = _build(2, "hexcore", [SIZE], WHOLE["hexcore"], elements=1000, checklist=[line], fix=WORDS)
    by = _by(_graph([one, two], "concerns", delivered="b1"))
    assert by["fix:b2"]["result"] == {"state": "not_solved", "says": "Faces not past 70 degrees non-orthogonality: still 75.7. "
                                      "An earlier mesh was handed over."}
    # (its number moved, and nobody said whether that is enough: what changed is said, and no more)
    by = _by(_graph([one, {**two, "checklist": [{**line, "measured": 71.2}]}], "concerns", delivered="b2"))
    assert by["fix:b2"]["result"] == {"state": "made", "says": "Faces not past 70 degrees non-orthogonality: 75.7 before, 71.2 now."}


def test_the_last_word_is_on_the_mesh_handed_over_whichever_was_reviewed_last():
    """Opus looked at the last fix's mesh, did not like it, and handed over the one before it; or the user took a mesh themself."""
    line = {"id": "L1", "says": "1 mm on the rib", "measured": 0.8, "passed": False}
    one = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, checklist=[line], review={"summary": "One line is missed.", "at": R.at(130)})
    two = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], elements=1100, checklist=[{**line, "measured": 0.5}, {**line, "id": "L2", "says": "2 mm on the plate"}],
                 fix=WORDS, review={"summary": "Two lines are missed.", "at": R.at(230)})
    ask = {"action": "rebuild", "after": "b1", "why": "A finer rib.", "at": R.at(135)}
    out = {"action": "deliver", "after": "b2", "why": "The first one is nearer to the plan.", "at": R.at(240)}
    by = _by(_graph([one, two], "concerns", decisions=[ask, out], delivered="b1"))
    last = by["review:last"]
    assert last["mesh"] == "First mesh" and last["handed"] == {"passed": 1, "of": 2} and last["open"] == [{"says": "1 mm on the rib", "value": 0.8, "much": "0.8"}]
    assert last["review"]["summary"] == "One line is missed." and last["decision"]["why"] == out["why"]
    assert [(r["name"], (r["saw"] or {}).get("summary")) for r in last["detail"]["rounds"]] == [
        ("Fix 1", "Two lines are missed."), ("First mesh", "One line is missed.")]
    # the user took the last one: the last word is on that mesh, and the first review speaks of its own alone
    by = _by(_graph([one, two], "not_reviewed", decisions=[ask], delivered="b2"))
    assert by["quality"]["mesh"] == "Fix 1" and "handed" not in by["review"] and by["review"]["mesh"] == "First mesh"
    assert by["review:last"]["mesh"] == "Fix 1" and by["review:last"]["handed"] == {"passed": 1, "of": 3}


@pytest.mark.parametrize(("engine", "at", "step"), [("gmsh", "volume", "filling the volume"), ("gmsh", "surface", "the thin sheet"),
                                                    ("snappy", "layers", "adding the wall layers"), ("hexcore", "volume", "building the cubes")])
def test_a_mesher_program_that_broke_off_is_one_plain_line_on_its_step(engine, at, step):
    """The error's own words are Opus's to read; the row says what happened, and the fix under it says the rest."""
    stop = ST.record({"kind": "unforeseen", "broke_off": True, "why": "signal 11"}, step, [])
    assert stop == {"at": at, "step": step, "kind": "unforeseen", "broke_off": True}
    one = _build(1, engine, [SIZE], WHOLE[engine], stop=stop, ok=False, error="Segmentation fault (core dumped)")
    by = _by(_graph([one], "running", done=False))
    assert by[at]["status"] in ("stopped", "waiting", "failed") and by[at]["stopped"] == "The meshing program broke off here."
    two = _build(2, engine, [SIZE], WHOLE[engine], elements=900, fix=WORDS)
    assert FIX.result_of(two, WHOLE[engine], one, at) == {"state": "solved", "says": "It got through this time."}


@pytest.mark.parametrize(("engine", "keys", "stop", "said"), [
    ("gmsh", ["edges", "surface", "volume"], {"at": "volume", "step": "filling the volume", "spots": 2}, "Stopped at filling the volume again: 2 places."),
    ("gmsh", ["edges", "surface", "volume"], {"at": "volume", "step": "filling the volume", "kind": "unforeseen", "broke_off": True}, "The meshing program broke off here again."),
    ("hexcore", [*WALL, "cubes"], {"at": "volume", "step": "a step that came to no result"}, "The mesher came to no result here again, so it was stopped."),
    ("hexcore", [*WALL, "cubes"], {"at": "volume", "step": "the machine's memory"}, "The machine's memory ran out here again."),
    # a build whose record does not say where: what its mesher did last, or nothing is claimed
    ("gmsh", ["edges", "surface", "volume"], None, "Stopped at the volume mesh again."),
    ("gmsh", [], None, "The build stopped again."),
])
def test_a_fix_that_did_not_get_through_says_where_it_stopped_and_why(engine, keys, stop, said):
    before = _build(1, engine, [SIZE], keys, ok=False, stop=stop or {"at": "volume", "step": "filling the volume"})
    again = _build(2, engine, [SIZE], keys, ok=False, fix=WORDS, **({"stop": stop} if stop else {}))
    assert FIX.result_of(again, [{"key": k} for k in keys], before, "volume") == {"state": "not_solved", "says": said}


def test_a_step_is_named_the_same_wherever_it_is_said():
    was = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], ok=False, stop={"at": "surface", "step": "reading the part"})
    now = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], ok=False, stop={"at": "volume", "step": "the thin sheet"})
    assert FIX.stop_line(now) == "Stopped at the thin part." and FIX.result_of(now, WHOLE["gmsh"], was, "surface")["says"].endswith("stopped at the thin part.")


def test_a_mesh_nobody_checked_never_shows_the_checks_of_another():
    line = {"id": "L1", "says": "1 mm on the rib", "measured": 0.8, "passed": False}
    one = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, checklist=[line])
    two = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], elements=1100, fix=WORDS)
    by = _by(_graph([one, two], "not_reviewed", delivered="b2"))
    assert by["quality"]["build"] == "b2" and by["quality"]["mesh"] == "Fix 1"
    assert not [c for c in by["quality"].get("checks") or [] if c["name"] == "1 mm on the rib"]


def test_a_check_met_with_no_number_of_its_own_says_it_passes_and_never_that_there_is_none():
    line = {"id": "L1", "says": "1 mm on the rib", "bar": "asked 1 mm"}
    one = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], checklist=[{**line, "measured": 0.6, "built": "0.6 mm", "passed": False}])
    two = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], checklist=[{**line, "passed": True}])
    assert FIX.result_of(two, [], one, "quality") == {"state": "solved", "says": "1 mm on the rib: passes now."}
    two["checklist"][0].update(measured=0.97, built="0.97 mm")
    assert FIX.result_of(two, [], one, "quality") == {"state": "solved", "says": "1 mm on the rib: asked 1 mm, 0.6 mm before, 0.97 mm now."}


def test_a_fix_whose_mesh_misses_something_new_says_so():
    a, b = ({"id": k, "says": says, "measured": v, "passed": False} for k, says, v in (("L1", "1 mm on the rib", 0.8), ("L2", "2 mm on the plate", 2.6)))
    one = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, checklist=[a, {**b, "passed": True}])
    two = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, checklist=[a, b], fix=WORDS)
    assert _by(_graph([one, two]))["fix:b2"]["result"] == {
        "state": "not_solved", "says": "1 mm on the rib: still 0.8. New: 2 mm on the plate: 2.6."}
    # (a line nobody had judged on the mesh before may have been missed there already)
    one["checklist"][1]["passed"] = None
    assert _by(_graph([one, two]))["fix:b2"]["result"]["says"] == "1 mm on the rib: still 0.8."


def test_opus_names_a_build_as_the_page_does():
    """Opus knows a run's builds by their ids; the page has names for them."""
    one = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, review={"summary": "b1 is good but for one place.", "at": R.at(130)})
    two = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, fix={**WORDS, "why": "A small rework of b1 there, as b1b has it."})
    three = _build(3, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, review={"summary": "All good.", "at": R.at(330)})
    by = _by(_graph([one, two, three], "passed", delivered="b3", decisions=[
        {"action": "rebuild", "after": "b1", "why": "One place of b1 is left.", "at": R.at(135)},
        {"action": "deliver", "after": "b3", "build": "b3", "why": "b3 keeps what b2 mended.", "at": R.at(340)}]))
    assert by["review"]["decision"]["why"] == "One place of the first mesh is left."
    assert by["review"]["review"]["summary"] == "the first mesh is good but for one place."
    assert by["fix:b2"]["fix"]["why"] == "A small rework of the first mesh there, as b1b has it."
    assert by["review:last"]["decision"]["why"] == f"{by['fix:b3']['label']} keeps what {by['fix:b2']['label']} mended."
    assert by["review:last"]["decision"]["build"] == "b3"         # (the page finds the mesh by it)


def test_a_change_that_stops_after_a_finished_mesh_leaves_the_steps_as_they_are():
    """Once there is a mesh, every later build stands after it in the order they were made: a stop of one is its own row's."""
    engine, controls, keys, words, raw, step, _line = ROUTES["hex core, wall"]
    good = _build(1, engine, controls, WHOLE[engine], elements=1000)
    ask = {"action": "rebuild", "after": "b1", "why": "The air between two blades is missing.", "at": R.at(130)}
    stop = _stopped(2, engine, controls, keys, words, raw, fix=WORDS)
    done = _build(3, engine, controls, WHOLE[engine], elements=2000, fix=WORDS, review={"summary": "All of it is there.", "at": R.at(330)})
    out = {"action": "deliver", "after": "b3", "build": "b3", "why": "All of it is there.", "at": R.at(340)}
    g = _graph([good, stop, done], "passed", decisions=[ask, out], delivered="b3")
    order = [n["id"] for n in g["nodes"] if n["kind"] in ("review", "fix")]
    assert order == ["review", "fix:b2", "fix:b3", "review:last"]
    by = _by(g)
    assert by[step]["status"] == "done" and "stopped" not in by[step] and by["review"]["mesh"] == "First mesh"
    assert by["fix:b2"]["status"] == "tried" and by["fix:b3"]["result"]["state"] == "solved"


def test_a_step_before_the_stop_is_done_though_its_mesher_never_names_it():
    """The far field and the layers of a hex core have no lines of their own in some of its logs."""
    controls = [SIZE, {"id": "C2", "op": "domain"}, {"id": "C3", "op": "layers"}]
    first = _stopped(1, "hexcore", controls, [*WALL, "cubes", "cells", "checking"], "the finished cells", {"kind": "cells", "count": 9})
    by = _by(_graph([first], building={"build": "b2", "engine": "hexcore", "fix": WORDS, "controls": controls, "started_at": R.at(140)}))
    assert {s: by[s]["status"] for s in FIX.STEPS} == {"surface": "done", "far_field": "done", "volume": "done", "layers": "done", "quality": "stopped"}


def test_a_check_nobody_judged_on_the_new_mesh_is_not_solved():
    """The review is not asked of a mesh the final check already stops: its lines stay open there, whatever they measure."""
    def line(passed, measured):
        return [{"id": "N1", "says": "two elements through the tube wall", "passed": passed, "measured": measured}]
    first = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], checklist=line(False, 1.49))
    bad = [{"what": "elements past the shape limit", "under_floor": 6}]

    def came(**more):
        return _by(_graph([first, _build(2, "gmsh", [SIZE], WHOLE["gmsh"], fix=WORDS, **more)]))["fix:b2"]["result"]
    assert came(checklist=line(None, 1.45), final_check=bad) == {"state": "not_solved", "says": "New: elements past the shape limit: 6."}
    assert came(checklist=line(None, 1.45))["state"] == "made"
    assert came(checklist=line(True, 2.0)) == {"state": "solved", "says": "Two elements through the tube wall: 1.49 before, 2 now."}


def test_a_mesh_of_surfaces_alone_has_no_volume_step():
    for as_ in ("thin_sheet", "plane_stress"):
        controls = [SIZE, {"id": "C2", "op": "mesh_as", "as": as_}]
        ids = [n["id"] for n in _graph([_build(1, "gmsh", controls, ["edges", "surface"], elements=900)], "passed", delivered="b1")["nodes"]]
        assert "surface" in ids and "volume" not in ids


def test_several_fixes_of_different_steps_each_stand_under_their_own():
    """The wall crossed itself; past that the layers stopped, twice; past that a check was missed, and the last build met it."""
    controls = [SIZE, {"id": "C3", "op": "layers"}]
    def say(what):
        return {k: f"{what}: {k}" for k in WORDS}
    line = {"id": "L1", "says": "every cell's orthogonality at least 0.1"}
    rows = [
        _stopped(1, "hexcore", controls, WALL, "the wall surface", {"kind": "crossing", "count": 906}),
        _stopped(2, "hexcore", controls, [*WALL, "cubes", "layers"], "the wall layers", {"kind": "cells", "count": 40}, fix=say("wall")),
        _stopped(3, "hexcore", controls, ["layers"], "the wall layers",
                 {"kind": "cells", "count": 9, "of_the_places_fixed": {"were": 40, "cured": 31, "still": 9}}, fix=say("layers")),
        _build(4, "hexcore", controls, ["layers", "cells", "checking"], elements=1000, fix=say("layers again"),
               checklist=[{**line, "measured": 0.02, "passed": False}]),
        _build(5, "hexcore", controls, WHOLE["hexcore"], elements=1100, fix=say("cells"), checklist=[{**line, "measured": 0.14, "passed": True}])]
    g = _graph(rows, "passed", delivered="b5")
    by = _by(g)
    assert _loops(g) == {"fix:b2": "surface", "fix:b3": "layers", "fix:b4": "layers", "fix:b5": "quality"}
    order = [n["id"] for n in g["nodes"] if n["id"] in FIX.STEPS or n["kind"] == "fix"]
    assert order == ["surface", "fix:b2", "volume", "layers", "fix:b3", "fix:b4", "quality", "fix:b5"]
    assert [(by[f]["label"], by[f]["status"], by[f]["result"]["state"], by[f]["result"]["says"]) for f in ("fix:b2", "fix:b3", "fix:b4", "fix:b5")] == [
        ("Fix 1", "done", "solved", "906 crossing triangles before, none now. The build then stopped at the wall layers."),
        ("Fix 2", "tried", "not_solved", "40 bad cells before, 9 of them still there."),
        ("Fix 3", "done", "solved", "9 bad cells before, none now."),
        ("Fix 4", "done", "solved", "Every cell's orthogonality at least 0.1: 0.02 before, 0.14 now.")]
    assert {by[s]["status"] for s in ("surface", "volume", "layers", "quality")} == {"done"}
    # on the way, while the fourth is at work: the wall is through, the layers are not, and what comes after waits
    now = _graph(rows[:3], building={"build": "b4", "engine": "hexcore", "fix": say("layers again"), "controls": controls})
    at = {n["id"]: n["status"] for n in now["nodes"]}
    assert (at["surface"], at["volume"], at["layers"]) == ("done", "done", "stopped") and at["fix:b4"] == "running"
    assert [n["id"] for n in now["nodes"]][-3:] == ["layers", "fix:b3", "fix:b4"]


@pytest.mark.parametrize(("before", "after", "state", "says"), [
    # (at a stop: `after` is the next stop, or None for a build that got through)
    ({"kind": "crossing", "count": 906}, None, "solved", "906 crossing triangles before, none now."),
    ({"kind": "stalled"}, None, "solved", "It got through this time."),
    ({"kind": "cells", "count": 4440}, {"kind": "cells", "count": 3700, "of_the_places_fixed": {"were": 4440, "still": 3590}},
     "not_solved", "4,440 bad cells before, 3,590 of them still there."),
    ({"kind": "cells", "count": 44}, {"kind": "cells", "count": 60}, "not_solved", "44 bad cells before, 60 now."),
    ({"kind": "crossing", "count": 12}, {"kind": "crossing", "count": 12}, "not_solved", "Stopped at the surface mesh again: 12 crossing triangles."),
])
def test_what_came_of_a_fix_is_said_with_the_number_that_shows_it(before, after, state, says):
    controls = [SIZE]
    first = _stopped(1, "gmsh", controls, ["surface"], "the surface mesh", before)
    then = _build(2, "gmsh", controls, WHOLE["gmsh"], elements=10) if after is None \
        else _stopped(2, "gmsh", controls, ["surface"], "the surface mesh", after)
    assert _by(_graph([first, then]))["fix:b2"]["result"] == {"state": state, "says": says}


def test_a_fix_that_could_not_run_or_that_made_the_mesh_worse_says_so():
    first = _stopped(1, "gmsh", [SIZE], ["surface"], "the surface mesh", {"kind": "crossing", "count": 3})
    not_run = {**first, "id": "b2", "stop": {**first["stop"], "not_run": True}}
    assert _by(_graph([first, not_run]))["fix:b2"]["result"] == {
        "state": "not_solved", "says": "The fix itself did not work, so nothing changed there."}
    line = {"id": "L1", "says": "shape at least 0.1", "measured": 0.04, "passed": False}
    mesh = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, checklist=[line])
    worse = _build(2, "gmsh", [SIZE], WHOLE["gmsh"], elements=1200, checklist=[line], not_kept={"worse_on": ["layer cover"]})
    nothing = _build(3, "gmsh", [SIZE], [], elements=1000, checklist=[line], applied=[{"id": "R1", "op": "rework", "done": False}])
    by = _by(_graph([mesh, worse, nothing]))
    assert by["fix:b2"]["result"] == {"state": "undone", "says": "It made the mesh worse (layer cover), so the one before was kept."}
    assert by["fix:b3"]["result"] == {"state": "undone", "says": "Nothing there got better, so the mesh was left as it was."}


def test_a_missed_check_marks_the_quality_step_until_it_is_met():
    """The mesh is there and one check is missed: that step is what is being mended, so it is neither grey nor green."""
    miss = {"id": "L1", "says": "every element's shape at least 0.1", "measured": 0.04, "passed": False}
    first = _build(1, "gmsh", [SIZE], WHOLE["gmsh"], elements=1000, checklist=[miss])
    by = _by(_graph([first], building={"build": "b2", "engine": "gmsh", "fix": WORDS, "controls": [SIZE]}))
    assert by["quality"]["status"] == "stopped" and by["quality"]["stopped"] == "Every element's shape at least 0.1: 0.04."
    assert by["fix:b2"]["fixes"] == "quality" and by["volume"]["status"] == "done"


def test_the_fixes_inside_a_thin_parts_build_are_rows_under_its_surface():
    """A thin part's build stops at a face and goes on in the same build: each fix there is a fix like any other."""
    controls = [SIZE, {"id": "C2", "op": "mesh_as", "as": "thin_sheet"}]
    inside = [{**WORDS, "how": "size", "changed": False}, {**WORDS, "name": "Merged the two strips", "how": "merge", "changed": True}]
    missed = {"id": "L1", "says": "98 % quads", "measured": 91.0, "passed": False}
    rows = [_build(1, "gmsh", controls, ["edges", "surface"], elements=900, inside=inside, checklist=[missed]),
            _build(2, "gmsh", controls, ["edges", "surface"], elements=950, fix=WORDS, checklist=[{**missed, "measured": 99.0, "passed": True}])]
    g = _graph(rows, "passed", delivered="b2")
    by = _by(g)
    assert _under(g, "surface") == ["fix:b1:1", "fix:b1:2"] and _under(g, "quality") == ["fix:b2"]
    assert [by[f]["label"] for f in ("fix:b1:1", "fix:b1:2", "fix:b2")] == ["Fix 1", "Fix 2", "Fix 3"]
    assert by["fix:b1:1"]["fix"] == WORDS and by["fix:b1:1"]["result"]["state"] == "not_solved"
    assert by["fix:b1:2"]["fix"]["name"] == "Merged the two strips" and by["fix:b1:2"]["result"]["state"] == "solved"
    assert BG.names_of(rows) == ["First mesh", "Fix 3"]


def test_an_older_run_shows_the_reason_it_gave_at_the_time():
    """Runs from before a fix had to carry its words kept Opus's reason on the command, on the decision, or on the build."""
    first = _stopped(1, "gmsh", [SIZE], ["surface"], "the surface mesh", {"kind": "crossing", "count": 3})
    cmd = {"id": "F9", "op": "remesh", "faces": ["F49"], "asked": {"how": "remesh"}, "note": "the strip folds over itself there"}
    for row, decisions, why in (
            (_build(2, "gmsh", [SIZE, cmd], WHOLE["gmsh"]), [{"action": "rebuild", "after": "b1", "why": "from the decision"}], cmd["note"]),
            (_build(2, "gmsh", [SIZE], WHOLE["gmsh"]), [{"action": "rebuild", "after": "b1", "why": "from the decision"}], "from the decision"),
            (_build(2, "gmsh", [SIZE], WHOLE["gmsh"], note="from the build"), [], "from the build")):
        assert _by(_graph([first, row], decisions=decisions))["fix:b2"]["fix"] == {"why": why}
    # none was given: nothing is made up for it
    assert "fix" not in _by(_graph([first, _build(2, "gmsh", [SIZE], WHOLE["gmsh"])]))["fix:b2"]
