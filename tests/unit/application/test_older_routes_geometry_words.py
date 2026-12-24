# Responsibility: Verify that on a part Opus owns no word rule reads the user's words for the part check's stage
#   (older-routes clean-out, application.md 13-15; FLOW-10): the flow kind comes from the measured shape and what Opus
#   set, never from the word tables; which way is up, the flow's direction and the ground are read from nothing here (Opus
#   sets them in its plan: tests/unit/engineer/test_flow_setup); no fixed flow question is carried or posted. And that a part no Opus path owns keeps the older stage: the words read by rule,
#   the one fixed question. Before the plan step throughout.
# Boundaries: the stored check, the store and the session are stood in for; the flow-kind authority, the set-up
#   rules, the naming's proposal, the restage, the tool and the stage's read route are the real ones. No model, no CAD.
from __future__ import annotations

import copy
import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from meshpipeline.application import flow_kind as fk
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import plan_record as PLAN
from meshpipeline.contracts import object_storage

SID = "cccc1111-2222-4222-b222-cccccccccccc"

#: a car body as the scout stores it (the Windsor body): 1055 x 429 x 343 mm
CAR = {
    "body_kind": "single_solid", "input_kind": "solid-body", "flow": "external",
    "size_mm": [1054.6, 428.8, 343.42], "scale_to_m": 0.001, "unit": "mm",
    "confidence": {"input_kind": 0.6, "openings": 0.0}, "notes": [], "openings": [],
    "up_evidence": {"axis": "+z", "confidence": 0.8, "reason": "it stands on 4 feet at its -z end"},
    "flow_axis_reading": [{"rule": "across", "axes": ["z"], "confidence": 0.6,
                           "reason": "one flat face covers the +z end, like a half model's symmetry plane"}],
    "reading": {"read": True, "symmetry": {"mirror": [False, False, False]}},
}
#: a straight convex bar with two flat ends: the shape cannot tell through from around (FLOW-2, undecided)
BAR = {"body_kind": "bar", "flow": "internal", "input_kind": "fluid-domain", "size_mm": [40.0, 40.0, 200.0],
       "scale_to_m": 0.001,
       "openings": [{"id": 1, "role": "inlet", "normal": [0, 0, -1], "centroid_mm": [20, 20, 0], "diameter_mm": 40.0},
                    {"id": 2, "role": "outlet", "normal": [0, 0, 1], "centroid_mm": [20, 20, 200], "diameter_mm": 40.0}]}
VISION = {"part": "car body", "flow": "external", "input_kind": "solid-body", "openings": [], "confidence": 0.8}


def _key(name: str) -> str:
    return gc.check_object_key(SID, name)


class _Store:
    def __init__(self, objects: dict | None = None):
        self.objects = {_key(n): json.dumps(v).encode() for n, v in (objects or {}).items()}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = local_path.read_bytes()

    def delete_object(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        del self.objects[object_key]

    def create_download_url(self, *, object_key, expires_in):
        return f"https://pictures/{object_key}"

    def json(self, name: str):
        got = self.objects.get(_key(name))
        return None if got is None else json.loads(got)


@pytest.fixture
def store(monkeypatch):
    def _with(objects: dict | None = None) -> _Store:
        s = _Store(objects)
        monkeypatch.setattr(object_storage, "get_object_store", lambda: s)
        return s
    return _with


@pytest.fixture
def no_word_rules(monkeypatch):
    """Every word rule the stage had: reading the user's words on Opus's part fails the test."""
    def _read(*a, **k):
        raise AssertionError("a word rule read the user's words on a part Opus owns")
    monkeypatch.setattr(fk, "words_reading", _read)


def _named(facts: dict, opus: dict | None, words: str = "") -> dict:
    facts = copy.deepcopy(facts)
    proposal = gc._proposal(facts, dict(VISION), words=words, opus=opus)
    gc.stamp_flow_kind(facts, proposal["flow_kind"])
    return {"status": "ready", "named": True, "written_at": 1.0, "facts": facts, "vision": dict(VISION),
            "proposal": proposal, "purpose_text": words, "opus_stage": opus, "snapshots": []}


# ------------------------------------------------------------------------ the thresholds (FLOW-2) ----
def test_decide_at_sits_between_what_the_corpus_scored_deciding_and_undeciding():
    """DECIDE_AT is the measured boundary: every deciding situation scored at least 0.65 on the labelled corpus (SURE),
    every situation that cannot tell 0.5 or less."""
    assert min(fk.SURE.values()) >= fk.DECIDE_AT > 0.5
    assert fk.geometry_reading(BAR).confidence <= 0.5 < fk.DECIDE_AT


# ----------------------------------------------------------------------------- the flow kind ----
def test_on_opus_s_part_the_words_are_not_read_and_no_fixed_question_is_carried(no_word_rules):
    record = fk.decide(BAR, words="it's internal flow", opus={})
    assert record["kind"] == fk.UNDECIDED and record["by"] != "words"
    assert "question" not in record                 # Opus asks in its own words


def test_on_opus_s_part_what_opus_set_from_the_words_decides(no_word_rules):
    record = fk.decide(CAR, words="ignored", opus={"flow": "internal", "flow_said": "it's internal flow",
                                                    "flow_why": "the user says the flow goes inside"})
    assert record["kind"] == fk.INTERNAL and record["by"] == "opus" and record["rule"] == fk.RULE_OPUS
    assert record["confidence"] == 0.95 and "question" not in record
    assert 'you said "it\'s internal flow"' in record["reasons"][0]
    assert any("your words win" in r for r in record["reasons"])       # the shape read a body: kept as a reason


def test_a_part_no_opus_path_owns_keeps_the_word_rules_and_the_fixed_question():
    assert fk.decide(BAR, words="it's internal flow")["by"] == "words"
    # the fixed question is the intake's own (flow.FLOW_KIND_QUESTION), never a field of the record (wave 9)
    from meshpipeline.agents.intake import flow as intake_flow
    assert fk.decide(BAR, words="CFD please")["kind"] == fk.UNDECIDED
    assert fk.QUESTION in intake_flow.FLOW_KIND_ASKED


# ------------------------------------------------------------------------------- the set-up ----


def test_on_opus_s_part_the_nose_in_the_words_is_not_read_by_rule(no_word_rules):
    """'the nose points +x' typed on Opus's part: no pattern turns it into a direction, and no length of the part does."""
    p = gc._proposal(copy.deepcopy(CAR), dict(VISION), words="the nose points +x", opus={})
    assert p["flow_axis"] == p["up_axis"] == "" and p["grounded"] is None


def test_on_opus_s_part_what_an_older_plan_s_record_has_of_the_user_s_words_is_still_read(no_word_rules):
    opus = {"flow_axis": "-x", "flow_axis_said": "the nose points +x", "grounded": True,
            "grounded_said": "it sits on the ground"}
    p = gc._proposal(copy.deepcopy(CAR), dict(VISION), words="", opus=opus)
    assert p["flow_axis"] == "-x" and p["grounded"] is True and p["reference_length_mm"] == 1054.6 and not p["up_axis"]


def _by_the_old_rules(record: dict) -> dict:
    """The same record as a version before this one stored it: the shape rules' up, direction, ground and far field in it."""
    old = {**record["proposal"], "flow": "external", "up_axis": "+z", "up_axis_confidence": 0.8, "flow_axis": "+x", "flow_axis_guessed": True,
           "grounded": True, "reference_length_mm": 1054.6, "extents": {"upstream": 5.0, "downstream": 10.0, "lateral": 5.0, "vertical": 5.0},
           "notes": ["The flow is proposed along +x: its longest side. Please confirm it on the picture.", "The file states no unit."]}
    return {**record, "proposal": old}


@pytest.mark.parametrize("opus", [{}, {"flow": "external", "analysis": "external"}])
def test_what_the_old_shape_rules_left_in_a_stored_check_counts_for_nothing(store, opus):
    record = _by_the_old_rules(_named(CAR, opus))
    store({gc.OPUS_STAGE: opus, "scout.json": record})
    p = gc.served_for_opus(SID, record)["proposal"]
    assert p["up_axis"] == p["flow_axis"] == "" and p["grounded"] is None and p["reference_length_mm"] is None
    assert "extents" not in p and p["notes"] == ["The file states no unit."]
    from meshpipeline.application import card_part as CARD
    stage = CARD.stage_of(SID)
    assert not stage.get("up_axis") and not stage.get("flow_axis") and stage.get("grounded") is None


def test_the_user_s_own_words_in_an_older_record_and_a_typed_length_still_count(store):
    opus = {"flow_axis": "-x", "up_axis": "+z", "grounded": False}
    record = _by_the_old_rules(_named(CAR, opus))
    record["proposal"].update(reference_length_mm=900.0, reference_length_typed=True)
    store({gc.OPUS_STAGE: opus, "scout.json": record})
    p = gc.served_for_opus(SID, record)["proposal"]
    assert (p["up_axis"], p["flow_axis"], p["grounded"], p["reference_length_mm"]) == ("+z", "-x", False, 900.0)


# ------------------------------------------------------------------------ the marker and restage ----
def test_the_marker_follows_whether_opus_owns_the_part(store):
    s = store()
    gc.sync_opus_stage(SID, True)
    assert s.json(gc.OPUS_STAGE) == {} and gc.read_opus_stage(SID) == {}
    gc.sync_opus_stage(SID, False)
    assert s.json(gc.OPUS_STAGE) is None and gc.read_opus_stage(SID) is None


def test_a_stage_named_under_the_word_rules_is_drawn_again_without_them_once_opus_owns_it(store, monkeypatch):
    s = store({"scout.json": _named(CAR, None, words="nose towards +x")})
    assert s.json("scout.json")["proposal"]["flow_axis"] == ""        # (no rule reads a direction from words either)
    assert gc.sync_opus_stage(SID, True) is True
    again = s.json("scout.json")
    assert again["opus_stage"] == {} and again["proposal"]["flow_axis"] == ""
    assert gc.sync_opus_stage(SID, True) is False              # in step: nothing drawn twice


def test_the_naming_on_opus_s_part_hands_the_rules_no_words(store, monkeypatch):
    """The naming's flow branch reads the marker: on Opus's part the rules get "" and the stored record carries what
    Opus set; the picture model reads the geometry only (wave 4, decision 3: Opus reads the words)."""
    s = store({gc.OPUS_STAGE: {}})
    seen: dict = {}

    def vision(facts, shots, *, purpose_text, session_id, owner_id, rule_words=None):
        seen.update(model=purpose_text, rules=rule_words)
        return {"error": "no model in this test"}
    monkeypatch.setattr(gc, "_name_with_vision", vision)
    monkeypatch.setattr(gc, "_keep_flow_parts", lambda *a, **k: None)
    monkeypatch.setattr(gc, "_keep_shape_traits", lambda *a, **k: None)
    monkeypatch.setattr(gc, "_land_named", lambda sid, result: {**result, "status": "ready"})
    stored = {"status": "scouted", "facts": copy.deepcopy(BAR), "snapshots": []}
    monkeypatch.setattr(gc, "read_check", lambda sid: stored)
    landed = gc._name(session_id=SID, owner_id="alice", purpose_text="it's internal flow, CFD", interpretation=None)
    assert seen["model"] == "" and not seen["rules"]
    assert landed["opus_stage"] == {} and landed["proposal"]["flow_kind"]["by"] != "words"
    assert "question" not in landed["proposal"]["flow_kind"]
    assert s.json(gc.OPUS_STAGE) == {}


@pytest.mark.parametrize("owned", [True, False])
def test_the_flow_naming_keeps_the_parts_checklist_only_off_opus_s_part(store, monkeypatch, owned):
    """Wave 12 decision 4 (cfd R1): the parts kept for a checklist on the flow naming are read only by the kept 2D
    flow route (engines/flow_2d_parts.CONSUMER). On Opus's part nothing is measured or stored for it; on the kept 2D
    flow route (Opus's set_route two_d, opus_meshes false: the real row, read by the real tripwire) they are kept."""
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.application import engineer_chat as EC
    store({gc.OPUS_STAGE: {}} if owned else {})
    if not owned:
        row = KP.session(messages=[{"role": "user", "content": "how hot does this board get"}], sid=SID)
        KP.assert_kept(row)
        monkeypatch.setattr(EC, "_load_row", lambda sid: (row, False))
    kept: list = []
    monkeypatch.setattr(gc, "_name_with_vision", lambda *a, **k: {"error": "no model in this test"})
    monkeypatch.setattr(gc, "_keep_flow_parts", lambda *a, **k: kept.append(a[0]))
    monkeypatch.setattr(gc, "_keep_shape_traits", lambda *a, **k: None)
    monkeypatch.setattr(gc, "_land_named", lambda sid, result: {**result, "status": "ready"})
    stored = {"status": "scouted", "facts": copy.deepcopy(BAR), "snapshots": []}
    monkeypatch.setattr(gc, "read_check", lambda sid: stored)
    gc._name(session_id=SID, owner_id="alice", purpose_text="2D flow over this section", interpretation=None)
    assert kept == ([] if owned else [SID])


# ------------------------------------------------------------------------------- the flow that is set ----
def test_the_flow_that_is_set_is_what_the_check_draws_whatever_it_read(store, no_word_rules):
    s = store({"scout.json": _named(BAR, {}), gc.OPUS_STAGE: {}})
    assert s.json("scout.json")["proposal"]["flow_kind"]["kind"] == fk.UNDECIDED
    for to, kind in ((PLAN.INTERNAL, fk.INTERNAL), (PLAN.EXTERNAL, fk.EXTERNAL), (PLAN.INTERNAL, fk.INTERNAL)):
        assert PLAN.set_analysis(SID, to, said="it's internal flow", why="x")
        record = s.json("scout.json")["proposal"]["flow_kind"]
        assert record["kind"] == kind and record["by"] == "opus" and record["rule"] == "FLOW-10"


# ------------------------------------------------------------------------ the upload's marker ----
@pytest.mark.parametrize("name,owned", [("car.step", True), ("car.stl", True), ("board.ecxml", False)])
def test_the_upload_marks_opus_s_part_for_the_naming(store, monkeypatch, name, owned):
    from meshpipeline.api.v1 import upload
    s = store()
    monkeypatch.setattr(gc, "start_scout", lambda *a, **k: True)
    upload._enqueue_geometry_check(SID, "alice", interpretation_payload=None, source_payload={
        "original_filename": name, "suffix_hint": "." + name.split(".")[-1]})
    assert (s.json(gc.OPUS_STAGE) == {}) is owned


# --------------------------------------------------------------------- the stage's read (poll) ----
@pytest.fixture
def served(monkeypatch):
    from meshpipeline.api.v1 import geometry as route
    from meshpipeline.application import geometry_hold as gh
    session = SimpleNamespace(id=uuid.UUID(SID), owner_id="alice", job_id=None, geometry_source_id=uuid.uuid4(),
                              geometry_interpretation_id=uuid.uuid4(), purpose="", dimensionality="",
                              intake_gate={}, intake_patches=[], user_notes=[],
                              messages=[{"role": "user", "content": "CFD please, it's internal flow"}])

    async def _owned(session_id, owner_id, organization_id):
        return session
    monkeypatch.setattr(route, "_owned_session", _owned)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace()
    from meshpipeline.persistence import session as dbmod
    monkeypatch.setattr(dbmod, "get_db", _db)

    async def _none(*a, **k):
        return None
    monkeypatch.setattr(gh, "interpretation_payload", _none)
    monkeypatch.setattr(gh, "unit_fixing_format", _none)
    asked: list = []

    async def _ask(*a, **k):
        asked.append(a)
        return "Is the flow through it or around it?"
    from meshpipeline.agents.intake import message
    monkeypatch.setattr(message, "ask_flow_kind", _ask)
    return route, session, asked


@pytest.mark.asyncio
async def test_the_poll_posts_no_flow_question_and_reads_no_stated_flow_on_opus_s_part(store, served, monkeypatch):
    from meshpipeline.agents.intake import flow as intake_flow
    route, session, asked = served
    session.geometry_source = SimpleNamespace(suffix_hint=".step", original_filename="bar.step")
    monkeypatch.setattr(intake_flow, "stated_flow_kind",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("the chat's words read by rule")))
    s = store({"scout.json": _named(BAR, None, words="CFD please")})
    d = await route.get_check(uuid.UUID(SID), "alice", "org-1")
    assert asked == [] and "ask" not in d
    assert "question" not in d["proposal"]["flow_kind"]          # drawn again as Opus's part: no fixed question
    assert s.json(gc.OPUS_STAGE) == {}


@pytest.mark.asyncio
async def test_the_poll_keeps_the_older_stage_on_a_part_no_opus_path_owns(store, served):
    route, session, asked = served
    session.geometry_source = SimpleNamespace(suffix_hint=".ecxml", original_filename="board.ecxml")
    store({"scout.json": _named(BAR, None, words="CFD please")})
    d = await route.get_check(uuid.UUID(SID), "alice", "org-1")
    assert d["proposal"]["flow_kind"]["kind"] == fk.INTERNAL   # the chat's "it's internal flow", read by rule (FLOW-1)
