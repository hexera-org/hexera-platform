# Responsibility: Verify BEFORE THE PLAN STEP (the part check open, no intake approval yet) that on a part Opus owns the
#   flow panel's inputs Opus had no tool for are Opus's to set from the user's words (engineer/ws_tools/stage_inputs,
#   console R1): an opening named, given a role, taken away, added on a hole the check found or given a diameter; what
#   the file is; the reference length; the leaks; the perforated plate's and the air region's answers - each kept beside
#   the check and drawn on the stage (geometry_check.restage applies it), and said to Opus in every turn.
# Boundaries: the tools and the proposal they draw, over a stood-in object store; no model, no database, no network.
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from meshpipeline.application import geometry_check as gc
from meshpipeline.application import plan_record as PLAN
from meshpipeline.contracts import object_storage

SID = "dddd1111-2222-4222-b222-dddddddddddd"

#: a pipe the fluid flows through: two ends measured, one hole more on its side the check found, a leak in its surface
PIPE = {"body_kind": "bar", "flow": "internal", "input_kind": "body-surface", "size_mm": [40.0, 40.0, 200.0],
        "scale_to_m": 0.001,
        "openings": [{"id": 1, "role": "inlet", "shape": "circle", "normal": [0, 0, -1], "centroid_mm": [20, 20, 0],
                      "diameter_mm": 40.0},
                     {"id": 2, "role": "outlet", "shape": "circle", "normal": [0, 0, 1], "centroid_mm": [20, 20, 200],
                      "diameter_mm": 40.0}],
        "holes": [{"kind": "rim", "shape": "circle", "centroid_mm": [0, 20, 100], "centroid_m": [0, 0.02, 0.1],
                   "normal": [-1, 0, 0], "diameter_mm": 8.0}],
        "leaks": {"found": 1, "close_up_to_mm": 0.5, "leaks": [{"width_mm": 0.3, "at_mm": [0, 0, 100]}]}}
CAR = {"body_kind": "single_solid", "input_kind": "solid-body", "flow": "external",
       "size_mm": [1054.6, 428.8, 343.42], "scale_to_m": 0.001, "unit": "mm", "notes": [], "openings": [],
       "up_evidence": {"axis": "+z", "confidence": 0.8, "reason": "feet"}, "reading": {"read": True}}
VISION = {"part": "a pipe", "openings": [], "confidence": 0.8}


def _key(name: str) -> str:
    return gc.check_object_key(SID, name)


class _Store:
    def __init__(self, objects: dict):
        self.objects = {_key(n): json.dumps(v).encode() for n, v in objects.items()}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = local_path.read_bytes()

    def delete_object(self, *, object_key):
        self.objects.pop(object_key, None)

    def json(self, name: str):
        got = self.objects.get(_key(name))
        return None if got is None else json.loads(got)


def _named(facts: dict, opus: dict | None) -> dict:
    facts = copy.deepcopy(facts)
    proposal = gc._proposal(facts, dict(VISION), words="", opus=opus)
    return {"status": "ready", "named": True, "written_at": 1.0, "facts": facts, "vision": dict(VISION),
            "proposal": proposal, "purpose_text": "", "opus_stage": opus, "snapshots": []}


@pytest.fixture
def store(monkeypatch):
    def _with(facts: dict, opus: dict | None = None):
        opus = {"analysis": PLAN.OF_FLOW[facts["flow"]], "flow": facts["flow"]} if opus is None else opus
        s = _Store({"scout.json": _named(facts, opus), gc.OPUS_STAGE: opus})
        monkeypatch.setattr(object_storage, "get_object_store", lambda: s)
        return s
    return _with


@pytest.fixture
def tools(monkeypatch):
    from meshpipeline.application import card_rule as CR
    from meshpipeline.engineer.ws_tools import stage_inputs as T

    def _said(text: str, **t):
        monkeypatch.setattr(CR, "quoted", lambda session, said: "" if said and said in text
                            else "`said` must be the user's own words from this message")
        return SimpleNamespace(session_id=SID, t=t, purpose="cfd")
    return T, _said


def test_both_tools_are_registered_for_the_lead_s_talk():
    import importlib
    import pkgutil

    from meshpipeline.engineer import ws_registry as WR
    from meshpipeline.engineer import ws_tools
    from meshpipeline.engineer.ws_tools import stage_inputs
    assert "stage_inputs" in [m.name for m in pkgutil.iter_modules(ws_tools.__path__)]     # load_all loads it
    if WR.registered("set_stage_openings") is None:      # (another test cleared the registry)
        importlib.reload(stage_inputs)
    for name in ("set_stage_openings", "set_stage_inputs"):
        got = WR.registered(name)
        assert got is not None and "talk" in got.lists and "lead" in got.roles, name


def test_opus_names_an_opening_adds_one_on_a_hole_and_takes_one_away(store, tools):
    s = store(PIPE)
    T, said = tools
    words = "call the bottom one water_in, the side hole is a drain, and the top end is closed"
    out = T.set_stage_openings(said(words), {"said": words, "why": "names and roles",
                                             "openings": [{"id": 1, "name": "water_in"}, {"id": 2, "remove": True}],
                                             "add": [{"hole": 0, "name": "drain", "role": "outlet"}]})
    assert out["kept"] and out["stage"] == "shown now", out
    openings = {o["id"]: o for o in s.json("scout.json")["proposal"]["openings"]}
    # (named alone: its role is still only the check's suggestion, and Opus is told so)
    assert openings[1]["name"] == "water_in" and openings[1]["role"] == "inlet" and not openings[1].get("set")
    assert out["still_open"] == T.openings_due({"flow": "internal", "openings": list(openings.values())})
    assert openings[2]["role"] == "not_an_opening"
    assert openings[3]["name"] == "drain" and openings[3]["role"] == "outlet" and openings[3]["diameter_mm"] == 8.0
    assert openings[3]["centroid_mm"] == [0, 20, 100] and openings[3]["added"] is True
    # what Opus set is kept beside the check, with the user's words, and stays through a redraw of the stage
    assert s.json(gc.OPUS_STAGE)["inputs"]["said"] == words
    gc.restage(SID)
    assert {o["id"]: o.get("name") for o in s.json("scout.json")["proposal"]["openings"]}[3] == "drain"


def test_an_opening_opus_added_and_then_took_away_goes_altogether(store, tools):
    s = store(PIPE)
    T, said = tools
    T.set_stage_openings(said("add the side hole"), {"said": "add the side hole", "why": "x", "add": [{"hole": 0}]})
    T.set_stage_openings(said("no, drop it again"), {"said": "no, drop it again", "why": "x",
                                                    "openings": [{"id": 3, "remove": True}]})
    assert [o["id"] for o in s.json("scout.json")["proposal"]["openings"]] == [1, 2]


def test_opus_sets_an_opening_by_its_own_reading_and_where_the_check_found_none(store, tools):
    # Areen 22 Dec: Opus decides the openings from the pictures and the words; only words given as the user's are held
    # to be theirs
    s = store(PIPE)
    T, said = tools
    out = T.set_stage_openings(said("mesh the water inside"), {
        "why": "the side branch is the way out, the top is a plug", "openings": [{"id": 2, "role": "not_an_opening"}],
        "add": [{"at_mm": [20, 40, 50], "diameter_mm": 12, "faces": [0, 1, 0], "role": "outlet", "name": "branch"}]})
    assert out.get("kept"), out
    ops = {o["id"]: o for o in s.json("scout.json")["proposal"]["openings"]}
    assert ops[2]["role"] == "not_an_opening"
    assert ops[3]["name"] == "branch" and ops[3]["role"] == "outlet" and ops[3]["centroid_mm"] == [20.0, 40.0, 50.0]
    assert "refused" in T.set_stage_openings(said("mesh the water inside"), {"why": "x", "add": [{"at_mm": [20, 40]}]})


def test_a_diameter_opus_sets_is_the_opening_s_size(store, tools):
    s = store(PIPE)
    T, said = tools
    T.set_stage_openings(said("the inlet is 38 mm across"), {"said": "the inlet is 38 mm across", "why": "x",
                                                             "openings": [{"id": 1, "diameter_mm": 38}]})
    o = s.json("scout.json")["proposal"]["openings"][0]
    assert o["shape"] == "circle" and o["diameter_mm"] == 38.0


def test_opus_sets_the_file_kind_and_the_leaks(store, tools):
    s = store(PIPE)
    T, said = tools
    words = "it's the fluid volume, and leave the gaps open"
    out = T.set_stage_inputs(said(words), {"said": words, "why": "x", "input_kind": "fluid-domain",
                                           "close_leaks": False})
    assert out["kept"], out
    p = s.json("scout.json")["proposal"]
    assert p["input_kind"] == "fluid-domain" and p["leaks"]["off"] is True
    T.set_stage_inputs(said("close gaps up to 1 mm"), {"said": "close gaps up to 1 mm", "why": "x",
                                                       "leak_size_mm": 1.0})
    p = s.json("scout.json")["proposal"]
    assert "off" not in p["leaks"] and p["leaks"]["close_up_to_mm"] == 1.0 and p["input_kind"] == "fluid-domain"


def test_opus_sets_the_reference_length_round_a_body(store, tools):
    s = store(CAR)
    T, said = tools
    out = T.set_stage_inputs(said("use 2.7 m as the reference length"),
                             {"said": "use 2.7 m as the reference length", "why": "x", "reference_length_mm": 2700})
    assert out["kept"], out
    p = s.json("scout.json")["proposal"]
    assert p["reference_length_mm"] == 2700.0 and p["reference_length_typed"] is True


@pytest.mark.parametrize("facts,args,refusal", [
    (PIPE, {"said": "x y", "why": "x"}, "nothing to set"),
    (PIPE, {"said": "nope", "why": "x", "input_kind": "fluid-domain"}, "user's own words"),
    (PIPE, {"said": "x y", "why": "x", "reference_length_mm": 100}, "through the part"),
    (CAR, {"said": "x y", "why": "x", "close_leaks": True}, "no leaks"),
    (PIPE, {"said": "x y", "why": "x", "holes": "yes"}, "perforated"),
    (PIPE, {"said": "x y", "why": "x", "air_region": "as_is"}, "air round a part"),
])
def test_set_stage_inputs_refuses_what_does_not_apply(store, tools, facts, args, refusal):
    store(facts)
    T, said = tools
    assert refusal in T.set_stage_inputs(said("x y"), args)["refused"]


@pytest.mark.parametrize("args,refusal", [
    ({"openings": [{"id": 9, "name": "a"}]}, "no opening 9"),
    ({"add": [{"hole": 4}]}, "no hole 4"),
    ({"openings": [{"id": 1, "diameter_mm": -3}]}, "above zero"),
    ({}, "nothing to set"),
])
def test_set_stage_openings_refuses_what_it_cannot_set(store, tools, args, refusal):
    store(PIPE)
    T, said = tools
    assert refusal in T.set_stage_openings(said("x y"), {"said": "x y", "why": "x", **args})["refused"]


def test_the_tools_refuse_during_a_run_off_opus_s_part_and_round_a_body_for_openings(store, tools, monkeypatch):
    T, said = tools
    store(PIPE)
    assert "run" in T.set_stage_openings(said("x y", running=True), {"said": "x y", "why": "x",
                                                                     "add": [{"hole": 0}]})["refused"]
    store(CAR)
    assert "around the part" in T.set_stage_openings(said("x y"), {"said": "x y", "why": "x",
                                                                   "add": [{"hole": 0}]})["refused"]
    s = store(PIPE)
    s.objects.pop(_key(gc.OPUS_STAGE))                    # no Opus path owns the part
    assert "not one you set" in T.set_stage_inputs(said("x y"), {"said": "x y", "why": "x",
                                                                 "input_kind": "solid-body"})["refused"]


def test_a_part_no_opus_path_owns_draws_nothing_opus_set():
    inputs = {"inputs": {"openings": {"1": {"name": "water_in"}}}}
    facts = copy.deepcopy(PIPE)
    assert gc._proposal(facts, dict(VISION), opus=None)["openings"][0].get("name") != "water_in"
    assert gc._proposal(copy.deepcopy(PIPE), dict(VISION), opus=inputs)["openings"][0]["name"] == "water_in"


def test_opus_is_told_the_stage_with_the_numbers_its_tools_take(store, tools):
    import asyncio
    store(PIPE)
    T, said = tools
    got = asyncio.run(T.stage_facts(said("x")))
    assert len(got) == 1 and got[0]["key"] == "part_check_stage"
    text = got[0]["text"]
    assert "#1" in text and "#2" in text and "hole 0: 8.0 mm across" in text and "1 leaks" in text, text
    # not on an FEA turn, and not while a run is going
    assert asyncio.run(T.stage_facts(SimpleNamespace(session_id=SID, t={}, purpose="fea"))) == []
    assert asyncio.run(T.stage_facts(SimpleNamespace(session_id=SID, t={"running": True}, purpose="cfd"))) == []


def test_the_suggested_roles_are_taken_only_when_opus_says_so_and_stay_when_the_check_measures_again(store, tools):
    s = store(PIPE)
    T, said = tools
    out = T.set_stage_openings(said("water through it"), {"said": "water through it", "why": "both ends",
                                                          "as_suggested": True})
    assert out["kept"] and "still_open" not in out
    assert {o["id"]: o["role"] for o in s.json("scout.json")["proposal"]["openings"] if o.get("set")} == {
        1: "inlet", 2: "outlet"}
    # the check measured again: the other end first, and a guess of its own - the roles stay where they were set
    again = copy.deepcopy(PIPE)
    again["openings"] = [{**again["openings"][1], "id": 1, "role": "inlet"},
                         {**again["openings"][0], "id": 2, "role": "outlet"}]
    drawn = gc._proposal(again, dict(VISION), words="", opus=s.json(gc.OPUS_STAGE))
    assert {tuple(o["centroid_mm"]): o["role"] for o in drawn["openings"]} == {(20, 20, 0): "inlet",
                                                                              (20, 20, 200): "outlet"}


# ------------------------------------------------------------------ the user's own changes on the part (22 Dec)
RIM = {"shape": "circle", "kind": "rim", "centroid_mm": [0, 20, 100], "centroid_m": [0, 0.02, 0.1], "normal": [-1, 0, 0],
       "diameter_mm": 8.0}


def _roles(s) -> dict:
    return {o["id"]: (o.get("name"), o["role"]) for o in s.json("scout.json")["proposal"]["openings"]}


def test_the_user_s_change_stands_over_the_check_and_opus_s_later_one_over_it(store, tools):
    s = store(PIPE)
    T, said = tools
    got = T.user_openings(SID, [{"id": 1, "role": "outlet", "name": "drain"}, {"id": 2, "role": "inlet"}], 0.001)
    assert [(o["id"], o["role"]) for o in got] == [(1, "outlet"), (2, "inlet")]
    assert _roles(s)[1] == ("drain", "outlet")
    gc.restage(SID)                                                    # any redraw keeps it
    assert _roles(s)[1] == ("drain", "outlet")
    assert T.stage_text(s.json("scout.json")["proposal"]).count("set by the user on the part") == 2
    words = "the drain is the inlet"
    T.set_stage_openings(said(words), {"said": words, "why": "turned", "openings": [{"id": 1, "role": "inlet"}]})
    assert _roles(s)[1] == ("drain", "inlet")
    assert T.stage_text(s.json("scout.json")["proposal"]).count("set by the user on the part") == 1
    # the page sending an answer with no change of the user's never puts the older one back
    assert {o["id"]: o["role"] for o in T.user_openings(SID, [], 0.001)} == {1: "inlet", 2: "inlet"}


def test_an_opening_added_on_the_part_is_removed_and_undone_and_sent_twice_is_one(store, tools):
    s = store(PIPE)
    T, _said = tools
    add = {"id": 3, "name": "drain", "role": "outlet", "add": RIM}
    T.user_openings(SID, [add], 0.001)
    got = T.user_openings(SID, [add], 0.001)
    assert [o["id"] for o in got] == [1, 2, 3] and got[2]["diameter_mm"] == 8.0 and got[2]["centroid_mm"] == [0, 20, 100]
    assert [o["id"] for o in T.user_openings(SID, [{"id": 3, "role": "not_an_opening", "gone": True}], 0.001)] == [1, 2]
    assert T.user_openings(SID, [add], 0.001)[2]["name"] == "drain"
    # one Opus added meanwhile keeps its number: the user's gets the next
    other = {"id": 3, "name": "side", "role": "inlet", "add": {**RIM, "centroid_mm": [0, 20, 50]}}
    got = T.user_openings(SID, [other, {"id": 3, "name": "side_2"}], 0.001)
    assert [(o["id"], o.get("name")) for o in got][2:] == [(3, "drain"), (4, "side_2")]
    assert _roles(s)[4] == ("side_2", "inlet")


def test_lengths_measured_in_another_unit_are_read_again_in_the_stage_s(store, tools):
    store(PIPE)
    T, _said = tools
    metres = {**RIM, "centroid_mm": [0, 20000, 100000], "centroid_m": [0, 20, 100], "diameter_mm": 8000.0}
    got = T.user_openings(SID, [{"id": 3, "name": "drain", "role": "outlet", "add": metres}], 1.0)
    assert got[2]["diameter_mm"] == pytest.approx(8000.0) and got[0]["diameter_mm"] == pytest.approx(40000.0)
    assert T.user_openings(SID, [], 0.001)[2]["diameter_mm"] == pytest.approx(8.0)


def test_opus_is_told_of_the_user_s_changes_once(store, tools):
    store(PIPE)
    T, _said = tools
    opus = SimpleNamespace(session_id=SID, purpose="cfd", s={}, t={})
    assert T.openings_changed_by_user(opus) is None
    T.user_openings(SID, [{"id": 2, "role": "not_an_opening"}, {"id": 3, "name": "drain", "role": "outlet", "add": RIM}], 0.001)
    words = T.openings_changed_by_user(opus)
    assert "removed opening 2" in words and 'added opening 3 "drain": outlet, 8.0 mm across' in words
    assert T.openings_changed_by_user(opus) is None
    T.user_openings(SID, [{"id": 3, "name": "waste"}], 0.001)
    words = T.openings_changed_by_user(opus)
    assert '"waste"' in words and "removed" not in words


def test_a_change_that_cannot_be_kept_is_said_and_a_flow_around_has_no_openings(store, tools, monkeypatch):
    store(PIPE)
    T, _said = tools
    monkeypatch.setattr(gc, "keep_opus_stage", lambda *_a: False)
    with pytest.raises(RuntimeError):
        T.user_openings(SID, [{"id": 1, "role": "outlet"}], 0.001)
    store(CAR)
    assert T.user_openings(SID, [{"id": 1, "role": "outlet"}], 0.001) is None


def test_a_bore_s_mouth_never_brings_back_the_flat_face_round_it(store, tools):
    facts = copy.deepcopy(PIPE)
    facts["openings"].append({"id": 3, "role": "not_an_opening", "shape": "circle", "normal": [-1, 0, 0],
                              "centroid_mm": [0, 20, 100], "diameter_mm": 90.0})
    s = store(facts)
    T, said = tools
    T.set_stage_openings(said("the side hole too"), {"said": "the side hole too", "why": "added", "add": [{"hole": 0}]})
    got = {o["id"]: (o["role"], o["diameter_mm"]) for o in s.json("scout.json")["proposal"]["openings"]}
    assert got[3] == ("not_an_opening", 90.0) and got[4] == ("outlet", 8.0)


def test_opus_s_own_reading_never_changes_what_the_user_set_on_the_part(store, tools):
    s = store(PIPE)
    T, said = tools
    T.user_openings(SID, [{"id": 1, "role": "outlet"}, {"id": 2, "role": "not_an_opening"},
                          {"id": 3, "role": "outlet", "add": RIM}, {"id": 3, "role": "not_an_opening", "gone": True}], 0.001)
    quiet = said("mesh it")
    for args in ({"openings": [{"id": 1, "role": "inlet"}]}, {"add": [{"hole": 0, "role": "inlet"}]},
                 {"openings": [{"id": 2, "role": "outlet"}]}):
        got = T.set_stage_openings(quiet, {"why": "as I read it", **args})
        assert "the user" in got.get("refused", ""), got
    assert {k: v[1] for k, v in _roles(s).items()} == {1: "outlet", 2: "not_an_opening"}
    words = "no, opening 1 is the inlet"
    assert T.set_stage_openings(said(words), {"said": words, "why": "turned", "openings": [{"id": 1, "role": "inlet"}]})["kept"]
    assert _roles(s)[1][1] == "inlet"


def test_what_the_user_set_on_the_part_is_what_the_card_gives_the_run(store, tools):
    from meshpipeline.application import card_part as CARD
    s = store(PIPE)
    T, said = tools
    assert "inlet" in T.openings_due(s.json("scout.json")["proposal"])            # a suggestion is nobody's answer
    T.user_openings(SID, [{"id": 1, "role": "inlet"}, {"id": 3, "name": "drain", "role": "outlet", "add": RIM}], 0.001)
    out = T.set_stage_openings(said("mesh it"), {"why": "the ends", "as_suggested": True})
    assert out["kept"] and "still_open" not in out
    ports = {p["name"]: (p["type"], p["near_mm"]) for p in CARD.patches_of(s.json("scout.json")["proposal"])
             if p["type"] in ("inlet", "outlet")}
    assert ports["drain"] == ("outlet", [0, 20, 100]) and len(ports) == 3, ports
    # the check measured again without finding that place: the user's opening is still where they put it
    again = {**copy.deepcopy(PIPE), "holes": []}
    drawn = gc._proposal(again, dict(VISION), words="", opus=s.json(gc.OPUS_STAGE))
    assert {p["name"]: (p["type"], p["near_mm"]) for p in CARD.patches_of(drawn) if p["type"] in ("inlet", "outlet")} == ports
    # (a name alone is not a role: Opus still sets that, and the name stays the user's)
    T.user_openings(SID, [{"id": 2, "name": "far end"}], 0.001)
    assert T.set_stage_openings(said("mesh it"), {"why": "x", "openings": [{"id": 2, "name": "other"}]})["refused"]


def test_a_question_nobody_answered_is_said_as_the_default_and_the_holes_the_run_closes_are_named():
    """It read "answered: Yes" though nobody had answered."""
    from meshpipeline.engineer.ws_tools import stage_inputs as T
    plate = {"flow": "internal", "openings": [{"id": 1, "role": "inlet", "set": True}, {"id": 2, "role": "outlet", "set": True},
                                              {"id": 3, "role": "not_an_opening"}],
             "perforated": {"question": "Is each hole an opening?", "answers": ["No, one plate", "Yes, each"]}}
    said = T.stage_text(plate)
    assert "not answered by anyone yet; built as the default: No, one plate" in said and "answered: Yes" not in said
    assert "answered: Yes, each" in T.stage_text({**plate, "perforated_answer": 1})
    assert "the run closes #3 for the mesh, never in the file" in said
    air = {"flow": "external", "air_region": {"line": "The file is the air round a part.", "answers": ["Yes", "No"]}}
    assert "built as the default: Yes" in T.stage_text(air)
    assert "answered: Yes" in T.stage_text({**air, "air_region": {**air["air_region"], "answer": 0}})
    # (while an inlet is missing each hole is still asked about on the card)
    asked = {**plate, "openings": [{"id": 2, "role": "outlet", "set": True}, {"id": 3, "role": "not_an_opening"}]}
    assert "STILL NEEDED before Proceed" in T.stage_text(asked) and "the run closes" not in T.stage_text(asked)
