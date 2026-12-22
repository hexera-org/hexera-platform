# Responsibility: Verify the engineer's own lines and examples say measured facts in the user's words (wave 9 decisions 5
#   and 6): face / edge / part ids never reach the user - the checker's "found broken" place is said in words
#   (end_to_end R4), the ask_user and region swarm examples Opus copies carry no id in the words the user reads (R5) -
#   and the delivered mesh's element order told to Opus is the measured one (R7).
# Boundaries: the session's line makers on a stand-in session and scene; the tool schemas as data. No model, no mesher.
from __future__ import annotations

import re
import types

from meshpipeline.engineer import tools as TL
from meshpipeline.engineer.session import EngineerSession

ID = re.compile(r"\b[FEP]\d+\b")


def _session(broken: list[dict]) -> types.SimpleNamespace:
    rows = {"F7": {"id": "F7", "kind": "Cylinder", "radius_mm": 1.5}, "E12": {"id": "E12", "kind": "Line",
                                                                            "length_mm": 4.0}}
    scene = types.SimpleNamespace(what=lambda refs: [rows[r] for r in refs if r in rows])
    ns = types.SimpleNamespace(s={"builds": {"b1": {"review": {"broken": broken}}}}, t={"lines": []},
                               _ensure_scene=lambda: scene)
    ns._place_words = lambda where: EngineerSession._place_words(ns, where)
    ns._broken_place = lambda where: EngineerSession._broken_place(ns, where)
    ns._not_met = lambda bid: EngineerSession._not_met(ns, bid)
    ns._row_said = lambda r: EngineerSession._row_said(ns, r)
    return ns


def test_a_broken_thing_the_checker_named_by_id_is_said_in_words():
    s = _session([{"what": "slivers at E12", "where": "F7, E12", "number": 0.02, "unit": ""},
                  {"what": "an inverted element", "where": "P2", "number": -0.1, "unit": ""},
                  {"what": "a fold", "where": "(10, 3, 4) mm", "number": 175.0, "unit": "deg"}])
    lines = EngineerSession.unmet_of(s, "b1")["lines"]
    assert lines[0] == ("Found broken: slivers at an edge on a cylindrical face of radius 1.5 mm and a straight "
                        "edge, 4 mm long (0.02)")
    assert lines[1] == "Found broken: an inverted element (-0.1)"
    assert lines[2] == "Found broken: a fold at (10, 3, 4) mm (175 deg)"
    assert not any(ID.search(x) for x in lines), lines


def test_the_ask_user_example_puts_no_id_in_the_question_or_its_readings():
    import json
    desc = next(t for t in TL.ALL if t["function"]["name"] == "ask_user")["function"]["description"]
    ex = json.loads(desc.split("Example input: ", 1)[1])
    assert not ID.search(ex["question"]) and not any(ID.search(r) for r in ex["readings"]), ex
    assert ex["highlight"] == ["F7", "F12"]      # the ids stay in `highlight`, which only draws them


def test_the_region_swarm_examples_name_regions_in_words():
    import inspect

    from meshpipeline.engineer.ws_tools import region_swarm as RS
    src = inspect.getsource(RS)
    names = re.findall(r'"(?:name|region)": "([^"]*)"', src)
    assert names and not any(ID.search(n) for n in names), names


def test_the_delivered_meshs_element_order_is_the_measured_one_never_a_default():
    """end_to_end R7: Opus is told the delivered mesh's MEASURED order; a flow mesh (no order measured) is told none,
    never "element_order 2"."""
    def ns(numbers, controls=()):
        n = types.SimpleNamespace(s={"builds": {"b1": {"numbers": numbers, "controls": list(controls)}}},
                                  t={"lines": []}, _user_meshes=lambda also=None: {}, _median_moved=lambda bid: "")
        n._not_met = lambda bid: EngineerSession._not_met(n, bid)
        return EngineerSession._delivering(n, "b1")
    assert ns({"elements": 10, "order": 1}, [{"op": "elements", "order": 2}])["element_order"] == 1
    assert ns({"elements": 10, "order": 2})["element_order"] == 2
    assert ns({"elements": 10})["element_order"] is None
