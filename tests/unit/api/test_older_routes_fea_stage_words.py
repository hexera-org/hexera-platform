# Responsibility: Verify that the FEA stage reads no user word by rule on a part Opus owns, BEFORE THE PLAN STEP (no
#   intake approval yet; wave 3, decision 1 - api R1/R2, application R1/R6/D3/D4, R2, R11, intake R1): on a file whose
#   faces nearly close (a GAP) the words "shell, 1.2 mm thick" neither lift the stop nor settle a shell, and the way on
#   says to tell the AI mesh engineer about the part, never a word formula; a surface file is a shell by its shape
#   alone, its thickness never taken from a regex; an assembly is served as measured, without the older route's
#   joins; the naming takes the route from what Opus set and the confirmed stage, never a word pattern; the flow
#   proposal puts no fixed question to the user; the old intake's shape traits are not measured. A part no Opus path
#   owns keeps every word reader (tests/unit/api/test_geometry_fea_confirm.py).
# Boundaries: the route with the session, the store and the chat turn stood in for (the FEA stage's own fixture). The
#   session is REALLY Opus's: a STEP upload whose set_route Opus kept on the message (purpose_map.with_route_set) -
#   engineer_chat.owns and fea_check.opus_stage are the real ones. No model, no CAD, no worker.
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from tests.unit.api.test_geometry_fea_confirm import _SHEET, SID, _surface_file, stage  # noqa: F401 - the fixture
from tests.unit.application.test_older_routes_geometry_words import CAR, VISION

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import fea_check, surface_check
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import purpose_map as pm

GAP = {**_SHEET, "kind": "gap", "open_share": 0.002}
CONFIRMED = f"sessions/{SID}/geometry_check/confirmed.json"


def _opus_s(session, words: str = "") -> None:
    """The session as a real Opus-owned FEA upload before the plan step: a STEP file, and Opus's set_route("fea")
    kept on the user's latest message (the words themselves are the user's, read by no rule)."""
    session.geometry_source = SimpleNamespace(suffix_hint=".step", original_filename="part.step")
    if words:
        session.messages.append({"role": "user", "content": words})
    session.messages[:] = pm.with_route_set(session.messages, "fea")


def _no_thickness_regex(monkeypatch):
    real = surface_check.thickness_of

    def _read(messages):
        assert not messages, "the thickness was read from the user's words on a part Opus owns"
        return real(messages)
    monkeypatch.setattr(surface_check, "thickness_of", _read)


# ------------------------------------------------------------------------- a gap file (api R1/R2, decision 1) ----
@pytest.mark.asyncio
async def test_on_opus_s_gap_file_the_word_shell_lifts_no_stop_and_the_way_on_names_no_word_formula(stage, monkeypatch):  # noqa: F811
    from fastapi import HTTPException

    session, store = stage(["FEA of this housing"], solids=0)
    _opus_s(session, "it is a sheet: shell, 1.2 mm thick")
    _surface_file(store, GAP)
    _no_thickness_regex(monkeypatch)
    assert EC.owns(session) and not session.intake_gate               # Opus's, before the plan step
    served = await route.get_check(SID, "alice", "org-1")
    fea = served["fea"]
    assert served["route"] == "fea" and fea["can_proceed"] is False and fea["blocked_kind"] == "gap"
    assert fea["way_out"] == surface_check.GAP_WAY_OUT_OPUS and '"' not in fea["way_out"]
    assert "shell" not in fea                                         # no shell fold from the words
    with pytest.raises(HTTPException) as err:
        await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    assert err.value.status_code == 409 and surface_check.GAP_WAY_OUT_OPUS in err.value.detail
    assert "shell, 1.2 mm thick" not in err.value.detail
    assert CONFIRMED not in store.objects                             # nothing settled: no fea_mesh_as "shell"
    assert EC.owns(session)                                           # ...so the part is still Opus's


_GAP_FACTS = {"source_format": "step", "solids": 0, "fea_measure": {"measured": True, "surface_model": GAP},
              "validity": {"clean": False, "kind": "brep", "summary": "the surface is not closed",
                           "reasons": [{"code": "open_shell", "severity": "error", "message": "not closed"}]}}


def test_off_opus_s_part_the_gap_keeps_its_word_way_on_and_on_opus_s_the_words_change_nothing():
    said = [{"role": "user", "content": "shell, 1.2 mm thick"}]
    assert fea_check.blocker(_GAP_FACTS)[2] == surface_check.GAP_WAY_OUT
    assert fea_check.blocker(_GAP_FACTS, said)[0] == ""                       # the kept route's word reader
    assert fea_check.blocker(_GAP_FACTS, said, opus=True) == (surface_check.GAP_WORDS, "gap",
                                                               surface_check.GAP_WAY_OUT_OPUS)



def test_on_opus_s_part_a_surface_or_unread_file_s_way_on_names_no_word_formula():
    """application R3: the surface stop and the unread surface on Opus's part say the file to upload and Opus's own way
    on (fea_engineer.NEXT_STEP), never "upload it again and say so" / "say so here"; off Opus's part as before."""
    from meshpipeline.engines.fea_engineer import NEXT_STEP
    tri = {"source_format": "stl", "solids": 1, "validity": {"clean": False, "kind": "triangles", "summary": "",
           "reasons": [{"code": "open_boundary", "severity": "error", "message": "open edges"}]}}
    unread = {**_GAP_FACTS, "fea_measure": {"measured": True, "surface_model": None}}
    for facts, kind in ((tri, "surface"), (unread, "surface_unread")):
        _blocked, got, way = fea_check.blocker(facts, None, live=False, opus=True)
        assert got == kind and way.endswith(NEXT_STEP) and "say so" not in way, (kind, way)
    assert fea_check.blocker(tri, None, live=False)[2] == fea_check.WAY_OUT_SOLID
    assert fea_check.blocker(unread, None, live=False)[2] == surface_check.UNREAD_WAY_OUT

def test_off_opus_s_part_the_kept_route_way_ons_name_no_word_to_type():
    """wave 6 F2 (fea.md ROUTE 1-3, decision 3): on a kept route the surface, gap and unread stops still say the
    file to upload and that the next message is read, but never "say so" nor a phrase in quotes to type."""
    tri = {"source_format": "stl", "solids": 1, "validity": {"clean": False, "kind": "triangles", "summary": "",
           "reasons": [{"code": "open_boundary", "severity": "error", "message": "open edges"}]}}
    unread = {**_GAP_FACTS, "fea_measure": {"measured": True, "surface_model": None}}
    for facts in (tri, unread, _GAP_FACTS):
        way = fea_check.blocker(facts, None, live=False)[2]
        assert way.startswith("To go on, ") and "next message here is read" in way, way
        assert "say so" not in way and '"' not in way and "again and say" not in way, way


def _with_problems(store) -> None:
    """The stored check as a readable STEP solid on which the CAD repair's inspection found a crossing (a warning,
    never a stop: MESH-1)."""
    from meshpipeline.application import intake_cad_check as ICC
    key = f"sessions/{SID}/geometry_check/scout.json"
    scout = json.loads(store.objects[key])
    scout["facts"].update(source_format="step", solids=1, **{ICC.FACT_KEY: ICC.view({"status": "repairable", "defects": [
        {"code": "self_intersection", "severity": "error", "count": 2, "entities": ["face:4", "face:9"]}]})})
    store.objects[key] = json.dumps(scout).encode()


@pytest.mark.asyncio
async def test_on_opus_s_part_the_stage_warns_without_the_rules_routes_try_anyway(stage):  # noqa: F811
    """fea.md ROUTE 4 (wave 6 F2): before the plan step, a part Opus owns is told what the check found, never the
    older route's "the mesh will be tried anyway ... the result notes the spot" (only its rules planning does that:
    fea_driver.suspect_note); off Opus's part the line stays."""
    session, store = stage(["FEA of this housing"], kept=None)
    _opus_s(session)
    _with_problems(store)
    assert EC.owns(session) and not session.intake_gate
    fea = (await route.get_check(SID, "alice", "org-1"))["fea"]
    assert any("faces 4 and 9" in w for w in fea["warnings"]), fea["warnings"]
    assert fea_check.TRY_ANYWAY not in fea["warnings"] and fea_check.TRY_ANYWAY not in fea["clean_summary"]
    assert fea_check.TRY_ANYWAY in fea_check.fea_view(json.loads(store.objects[
        f"sessions/{SID}/geometry_check/scout.json"])["facts"])["warnings"]            # the kept route keeps it


# --------------------------------------------------------------- a surface file: a shell by its shape alone ----
@pytest.mark.asyncio
async def test_on_opus_s_surface_file_the_shell_is_the_shape_s_and_no_thickness_is_read_from_the_words(stage, monkeypatch):  # noqa: F811
    session, store = stage(["FEA of this stamped bracket, 1.2 mm thick"], solids=0)
    _opus_s(session)
    _surface_file(store, _SHEET)
    _no_thickness_regex(monkeypatch)
    from meshpipeline.application import shell_elements
    monkeypatch.setattr(shell_elements, "said_in", lambda text: (_ for _ in ()).throw(
        AssertionError("the element kind was read from the user's words on a part Opus owns")))
    served = await route.get_check(SID, "alice", "org-1")
    shell = served["fea"]["shell"]
    assert shell["mesh_as"] == "shell" and shell["thickness_mm"] is None and "1.2" not in shell["label"]
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    assert "1.2 mm" not in out["message"]
    record = json.loads(store.objects[CONFIRMED])
    assert record["fea_mesh_as"] == "shell" and record["fea_mesh_as_picked"] == "shell (surface file)"
    assert record["fea_shell_thickness_mm"] is None


@pytest.mark.asyncio
async def test_on_opus_s_surface_file_the_card_carries_no_shell_planner_count_nor_elements_control(stage, monkeypatch):  # noqa: F811
    """api R1 (wave 9): the surface fold is its one line only on Opus's part - the shell planner's count
    (shell_check.with_shell_card) and the Quads | Triangles control never stand beside Opus's own plan (null)."""
    from meshpipeline.application import shell_check
    session, store = stage(["FEA of this stamped bracket"], solids=0)
    _opus_s(session)
    _surface_file(store, _SHEET)
    monkeypatch.setattr(shell_check, "with_shell_card", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("the shell planner's card was put on Opus's part")))
    served = await route.get_check(SID, "alice", "org-1")
    fea = served["fea"]
    assert fea["shell"]["mesh_as"] == "shell" and "elements" not in fea["shell"]
    assert fea["plan"] is None


# ----------------------------------------------------------------- an assembly: as measured (application R6) ----
_ASM = {"solids": 2, "fea_measure": {"measured": True, "assembly": {
    "parts": [{"id": "Part_1", "name": "Flange", "faces": 6}, {"id": "Part_2", "name": "Bolt", "faces": 6}],
    "interfaces": [{"id": "Interface_1", "kind": "gap", "parts": ["Part_1", "Part_2"], "gap_mm": 0.2,
                    "at_mm": [10.0, 5.0, 5.0], "area_mm2": 100.0, "faces": {}}],
    "joins": {"notes": ["Part_1 and Part_2 joined across a small gap"]}, "free_parts": [], "notes": []}}}


def test_on_opus_s_assembly_the_stage_serves_what_was_measured_and_no_rule_join():
    asm = fea_check.fea_view(copy.deepcopy(_ASM), opus=True)["assembly"]
    assert asm["summary"] == "2 parts, 1 across a small gap" and asm["interfaces"][0]["gap_mm"] == 0.2
    for rule in ("default", "gap_default", "pairs", "pair_types", "options", "gap_joins", "gap_question",
                 "join_notes", "overlap_note"):
        assert rule not in asm, rule
    kept = fea_check.fea_view(copy.deepcopy(_ASM))["assembly"]
    assert kept["default"] == "bonded" and kept["pairs"] and kept["gap_joins"]     # the older route's rule stays


def test_the_stage_puts_no_fixed_question_on_the_fea_view():
    view = fea_check.fea_view(copy.deepcopy(_ASM))
    assert "question" not in view and "question" not in view["assembly"]


# ------------------------------------------------------------------- the naming's route (application R2) ----
def _early(store, route_: str | None) -> None:
    from meshpipeline.artifact_keys import engineer_chat_key
    if route_ is not None:
        store.objects[engineer_chat_key(str(SID), EC.EARLY)] = json.dumps({"route": route_}).encode()


@pytest.mark.parametrize("early, confirmed, fea", [
    (None, None, False),             # no turn of Opus's asked yet: unsaid, never "stress analysis" read by rule
    ("", None, False),
    ("fea", None, True),
    ("plan", {"check_mode": "fea"}, True),       # at the plan step: the stage it was confirmed on
    ("plan", {"check_mode": ""}, False),
    ("plan", None, False),
])
def test_the_naming_on_opus_s_part_never_falls_back_to_the_words(stage, monkeypatch, early, confirmed, fea):  # noqa: F811
    _session, store = stage(["stress analysis of this bracket"], kept=None)
    _early(store, early)
    if confirmed is not None:
        store.objects[CONFIRMED] = json.dumps(confirmed).encode()
    monkeypatch.setattr(gc, "_is_fea", lambda text: (_ for _ in ()).throw(AssertionError("word pattern read")))
    assert gc.naming_is_fea(str(SID), "stress analysis of this bracket", {}) is fea


# ------------------------------------------------------- the flow proposal: no fixed question (application R11) ----
_PERF = {"proposed": True, "kind": "plate", "holes": 39, "hole_mm": 1.4, "thickness_mm": 5.0, "holes_openings": []}
_AIR = {"found": True, "confidence": 0.1, "line": "This file looks like the air around a part.", "rule": "AIR-tmp4"}


@pytest.mark.parametrize("opus", [{}, None])
def test_the_holes_and_the_air_region_ask_no_fixed_question_on_opus_s_part(opus):
    facts = {**copy.deepcopy(CAR), "perforated": dict(_PERF), "air_region": dict(_AIR)}
    p = gc._proposal(facts, dict(VISION), words="", opus=opus)
    if opus is None:
        assert p["perforated"]["question"].endswith("Flow goes through the holes?")
        assert p["air_region"]["question"]
        assert p["perforated"]["answers"] == list(gc.PERFORATED_ANSWERS)
        assert p["air_region"]["answers"] == list(gc.AIR_ANSWERS)
    else:
        assert p["perforated"]["question"] == gc.perforated_statement(_PERF) and "?" not in p["perforated"]["question"]
        assert p["air_region"]["question"] == "" and p["air_region"]["line"] == _AIR["line"]
        # wave 7 A2 (console R1): no fixed answers are served under Opus's statement either
        assert p["perforated"]["answers"] == [] and p["air_region"]["answers"] == []


def test_opus_s_stage_facts_name_its_answer_with_no_answers_served():
    """Console R1: the stage served on Opus's part carries no answers; what Opus is told still names its own pick."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    facts = {**copy.deepcopy(CAR), "perforated": dict(_PERF), "air_region": dict(_AIR)}
    p = gc._proposal(facts, dict(VISION), words="", opus={})
    p["perforated_answer"], p["air_region"]["answer"] = 1, 1
    said = SI.stage_text(p)
    assert f"answered: {gc.PERFORATED_ANSWERS[1]}" in said and f"answered: {gc.AIR_ANSWERS[1]}" in said


# ----------------------------------------------- the old intake's shape traits (intake R1) and the mid-surface ----
@pytest.mark.parametrize("owned", [True, False])
def test_the_naming_measures_the_old_intake_s_shape_traits_only_off_opus_s_part(stage, monkeypatch, owned):  # noqa: F811
    from tests.unit.application.test_older_routes_geometry_words import BAR

    from meshpipeline.application import shell_check
    _session, store = stage([])
    if owned:
        store.objects[gc.check_object_key(str(SID), gc.OPUS_STAGE)] = b"{}"
    kept = []
    monkeypatch.setattr(gc, "_name_with_vision", lambda *a, **k: {"error": "no model in this test"})
    monkeypatch.setattr(gc, "_keep_flow_parts", lambda *a, **k: None)
    monkeypatch.setattr(gc, "keep_face_map", lambda *a, **k: None)
    monkeypatch.setattr(gc, "_keep_shape_traits", lambda *a, **k: kept.append(a))
    monkeypatch.setattr(gc, "_land_named", lambda sid, result, stored: {**result, "status": "ready"})
    monkeypatch.setattr(shell_check, "cancel_quietly", lambda sid: None)
    stored = {"status": "scouted", "facts": copy.deepcopy(BAR), "snapshots": []}
    gc._name_after_wait(session_id=str(SID), owner_id="alice", purpose_text="internal flow, CFD",
                        interpretation=None, started=0.0, stored=stored, early=None)
    assert bool(kept) is (not owned)
