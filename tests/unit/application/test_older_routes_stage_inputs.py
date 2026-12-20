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
        opus = {} if opus is None else opus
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
    assert openings[1]["name"] == "water_in" and openings[1]["role"] == "inlet"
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
