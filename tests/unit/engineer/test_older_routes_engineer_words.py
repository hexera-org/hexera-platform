# Responsibility: The engineer session's own words and numbers after the wave-3 clean-out (end_to_end R1, R2, R3, R4, R8,
#   R9, R11, R12, R18, R19, R20; lead decisions 3, 4 and 6), each held at the stage before the plan step where it applies:
#   no internal id in a line the code adds, Opus asked again instead of a canned plan / question or an edited message,
#   the product's numbers read where they live, and every listing bar told.
# Boundaries: hand-made sessions and records (no CAD stack, no model): a Recorded port plays Opus.
from __future__ import annotations

import asyncio
import inspect
from pathlib import Path
from types import SimpleNamespace

from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.engineer import session as S


def _talk(tmp_path: Path, engineer=None, purpose: str = "fea") -> S.EngineerSession:
    """A session at the stage before the plan step: talk mode, nothing approved, nothing delivered."""
    s = S.EngineerSession(tmp_path / "run", purpose=purpose, routes={}, engineer=engineer, checker=None)
    s.t = {"mode": "talk", "words": "", "phase": "talk", "messages": [], "builds": [],
           "best": None}
    s._card_waits = lambda: False
    s._allowed_numbers = lambda *a, **k: {5.0}         # (the record's numbers, by hand: no part read here)
    return s


# --------------------------------------------------------------------------- R1: the floor's place in words, never ids
def test_the_floor_line_the_user_reads_says_the_place_in_words_and_counts_a_said_value_as_said(tmp_path):
    s = _talk(tmp_path)
    s._ensure_scene = lambda: SimpleNamespace(what=lambda refs: [
        {"id": "F15", "kind": "Cylinder", "radius_mm": 1.5}, {"id": "E7", "kind": "Line", "length_mm": 40.0}])
    catch = {"what": "elements past the shape limit", "measured": 0.06, "under_floor": 3,
             "where": {"touches": ["F15", "E7"], "part": "P1"}}
    s.s["builds"]["b6"] = {"final_check": [catch]}
    [line] = s._unnamed_floor("Done at 2 mm.", "b6")
    assert line == ("Elements past the shape limit: 3 element(s), measured 0.06 on a cylindrical face of radius 1.5 mm "
                    "and a straight edge, 40 mm long.")
    assert not any(i in line for i in ("F15", "E7", "P1"))
    # a report that says the value with the place in words (as the prompt asks) is not added to
    assert s._unnamed_floor("The worst is 0.06 at the slot end, on the 1.5 mm radius cylinder.", "b6") == []
    # Opus's own note keeps the ids it works on
    assert "at F15, E7" in S.EngineerSession._floor_line(catch)


def test_the_prompt_example_names_no_face_id():
    from meshpipeline.engineer import prompts as PR
    assert "face F15" not in PR.engineer() and "touches_what" in PR.engineer()


# --------------------------------------------- R4 + decision 6: the unreviewed line, no build id, the mesher plainly
def test_the_unreviewed_line_says_the_users_mesh_number_and_the_mesher_in_words_no_rewrite_changes(tmp_path):
    from meshpipeline.contracts.engine_text import without_tool_names
    s = _talk(tmp_path, purpose="cfd")
    s.s["turns"] = [{"delivered": "b2"}]
    s.s["builds"] = {"b2": {"ok": True, "reviewed": True}, "b6": {"ok": True, "engine": "snappy", "reviewed": False}}
    got = s._unreviewed("b6")
    assert "b6" not in got["said"] and "It is mesh 2, built as a snapped cube mesh" in got["said"]
    assert without_tool_names(got["said"]) == got["said"]
    s.s["builds"]["b6"]["engine"] = "bodyfit"
    assert "built by the hex core" in s._unreviewed("b6")["said"]


def test_the_safety_size_from_an_earlier_mesh_names_no_build_id(tmp_path):
    s = _talk(tmp_path)
    s.s["builds"]["b7"] = {"ok": True, "engine": "gmsh", "numbers": {"size_mm": {"median": 3.5}}}
    size, how = s._safety_size("gmsh")
    assert size == 3.5 and "b7" not in how


# ------------------------------------------------- R11 + R3: the product's numbers read, the engines not misstated
def test_the_prompt_and_the_count_check_read_the_cells_built_without_asking(monkeypatch):
    import meshpipeline.settings.policy as policy
    from meshpipeline.engineer import controls as CTL
    from meshpipeline.engineer import prompts as PR
    from meshpipeline.engineer.routes.layer_fit import LAYER_TOP_AIM_JUMP
    monkeypatch.setattr(policy, "CELL_BUILD_WITHOUT_ASKING", 30_000_000)
    text = " ".join(PR.engineer().split())
    assert "Above about 30 M cells needs the user's OK" in text and "about 30 million cells needs no question" in text
    assert "20 M" not in text and "20 million" not in text and "<<" not in text
    assert f"the product's own floor, {LAYER_TOP_AIM_JUMP:.2g}x" in text and "our own floor" not in text
    assert CTL.cells_need_ok() == 30_000_000
    assert not hasattr(CTL, "CELLS_NEED_OK")
    # (the stale "only the hex core is connected": look_engines says which are)
    assert "Only the hex core is connected" not in text and "look_engines marks connected" in text


def test_the_header_says_default_only_of_the_default_engine():
    src = inspect.getsource(S.EngineerSession)
    assert "is_default = self.s[\"engine\"] == CAT.default_engine(self.purpose)" in src


# ------------------------------------------ R8 + R9: out of refusals, Opus is asked again; its words never edited
def test_a_talk_reply_with_a_build_id_out_of_refusals_is_asked_of_opus_again_never_rewritten(tmp_path):
    eng = Recorded([reply(("reply", {"message": "It looks like the mesh you have."}))])
    s = _talk(tmp_path, eng)
    assert "build ids (b6)" in s._t_reply({"message": "It looks like b6."}, S.TurnOutcome())["refused"]
    asyncio.run(s._t_reply({"message": "It looks like b6."}, S.TurnOutcome()))
    assert s.t["reply"] == "It looks like the mesh you have."
    assert "mesh 6" not in s.t["reply"] and len(eng.requests) == 1
    # A WORDING FAULT NEVER COSTS THE MESSAGE (22 Dec): asked for again and again, and still an id in it, a true answer
    # goes as Opus wrote it - never edited, never swapped for the code's words
    eng = Recorded([reply(("reply", {"message": "It looks like b6."}))] * 2)
    s = _talk(tmp_path, eng)
    s._t_reply({"message": "It looks like b6."}, S.TurnOutcome())
    asyncio.run(s._t_reply({"message": "It looks like b6."}, S.TurnOutcome()))
    assert s.t["reply"] == "It looks like b6." and len(eng.requests) == 2
    # one that is not true does not: the record's own words go when Opus has none that are
    eng = Recorded([reply(("reply", {"message": "It is 7.3 mm."}))] * 2)
    s = _talk(tmp_path, eng)
    s._t_reply({"message": "It is 7.3 mm."}, S.TurnOutcome())
    asyncio.run(s._t_reply({"message": "It is 7.3 mm."}, S.TurnOutcome()))
    assert s.t["reply"] == s._record_reply() and "7.3" not in s.t["reply"]
    assert "I'll" not in s._record_reply() and "press proceed" not in s._record_reply().lower()


def test_a_question_with_unchecked_numbers_is_asked_of_opus_again_before_any_canned_words(tmp_path):
    eng = Recorded([reply(("reply", {"message": "Do you want the holes finer than the rest?"}))])
    s = _talk(tmp_path, eng)
    out = S.TurnOutcome()
    assert "1.75 is not in the record" in asyncio.run(s._t_ask_user({"question": "Use 1.75 mm? Shall I?"}, out))["refused"]
    asyncio.run(s._t_ask_user({"question": "Use 1.75 mm? Shall I?"}, out))
    assert out.messages == ["Do you want the holes finer than the rest?"]
    asked = eng.requests[0][0][-1]["content"]
    assert "Ask the user your question again" in asked


def test_a_plan_with_unchecked_numbers_is_asked_of_opus_again_from_its_checklist(tmp_path):
    eng = Recorded([reply(("reply", {"message": "About 5 mm everywhere, as the checklist says."}))])
    s = _talk(tmp_path, eng)
    def said():
        return asyncio.run(s._checked("Plan: 7.3 mm.", "plan", again="plan",
                                      facts={"checklist": [{"id": "A1", "says": "about 5 mm"}]},
                                      instead=lambda: "Plan: about 5 mm."))
    assert "7.3 is not in the record" in said()[0]["refused"]
    got, how = said()
    assert got is None and how == "About 5 mm everywhere, as the checklist says."
    assert "about 5 mm" in eng.requests[0][0][-1]["content"]


def test_the_run_box_line_is_opus_status_as_written_and_a_long_one_goes_back(tmp_path):
    from meshpipeline.engineer import tools as TL
    s = _talk(tmp_path)
    s.t.update(mode="turn", phase="build", builds=["b1"], decisions=[], stuck={}, rebuilds=0, best=None)
    s.s["builds"]["b1"] = {"ok": False}
    got = asyncio.run(s._t_decide({"action": "rebuild", "status": "x" * (TL.STATUS_MAX + 1)}, S.TurnOutcome()))
    assert "over 110" in got["refused"]
    got = asyncio.run(s._t_decide({"action": "rebuild", "status": "the face F3 is too coarse"}, S.TurnOutcome()))
    assert "F3" in got["refused"]
    asyncio.run(s._t_decide({"action": "rebuild", "status": "the holes are too coarse"}, S.TurnOutcome()))
    assert s.t["rebuild_why"] == "the holes are too coarse"
    from meshpipeline.engines import size_claims as B
    assert not any(hasattr(B, n) for n in ("short_reason", "plain_status", "without_build_ids", "without_place_ids"))


def test_the_codes_own_fallback_lines_never_speak_as_the_assistant(tmp_path):
    s = _talk(tmp_path)
    from meshpipeline.engines.fea_engineer import NEXT_STEP
    assert s._fallback_words("stopped") == f"No mesh could be built for this part, so nothing was delivered. {NEXT_STEP}"
    src = inspect.getsource(S.EngineerSession._fallback_end)
    assert "I couldn't" not in src and "The engineer could not answer just now" in src


def test_the_record_only_reply_ends_on_the_way_on_never_a_promise_from_typed_words(tmp_path):
    # re-audit 4 end_to_end R3: at the stage before the plan step nothing is measured from words - Opus plans and the
    # card's Proceed builds - so the record-only reply ends on fea_engineer.NEXT_STEP
    from meshpipeline.engines.fea_engineer import NEXT_STEP
    s = _talk(tmp_path)
    s._last_delivered = lambda: None
    for t in ({}, {"part_builds": ["b1"]}):
        s.t = {**s.t, **t}
        said = s._record_reply()
        assert said.endswith(NEXT_STEP) and "Say what" not in said and "ask about" not in said
    s._last_delivered = lambda: {"elements": 12000}
    assert s._record_reply().startswith("The mesh you have now has 12,000 elements.")


# --------------------------------------------------------------- R18: a worker's report is never cut silently
def test_a_workers_over_long_report_is_sent_back_with_the_limit(monkeypatch):
    from meshpipeline.engineer.ws_tools import worker as W
    kept = []
    monkeypatch.setattr("meshpipeline.application.study_service.worker_report",
                        lambda *a, **k: kept.append((a, k)))
    s = SimpleNamespace(role="worker", brief={"study_id": "st1", "build": 2}, t={}, session_id="x")
    got = W.report_to_lead(s, {"summary": "x" * (W.MAX_SUMMARY + 1), "found": ["y" * (W.MAX_LINE + 5)]})
    assert f"over {W.MAX_SUMMARY}" in got["refused"] and "found line 1" in got["refused"] and not kept
    spec = W.REPORT_TO_LEAD["function"]["parameters"]["properties"]
    assert str(W.MAX_SUMMARY) in spec["summary"]["description"] and str(W.MAX_LINE) in spec["found"]["description"]
    long_ok = "z" * (W.MAX_LINE - 1)
    assert W.report_to_lead(s, {"summary": "built", "left": [long_ok]})["kept"] is True
    assert kept[-1][1]["left"] == [long_ok]


# ------------------------------------------------------ R19: the repair choice the run set is told to Opus as a fact
def test_the_card_fact_tells_opus_the_repair_choice_the_run_set():
    from meshpipeline.engineer.ws_tools import part_facts as PF
    row = {"title": "Mesh", "revision": 2, "state": "waiting", "rows": [],
           "repair": {"choice": "repair", "why": "The CAD could not be meshed as it is.", "by": "run"}}
    text = PF.card_item(row)["text"]
    assert "The run set its repair choice to repair: The CAD could not be meshed as it is." in text
    assert "repair choice" not in PF.card_item({**row, "repair": {"choice": "repair", "by": "words"}})["text"]


# ----------------------------------------------------------------- R20 + R12: listing bars told, limits not copied
def test_the_bad_spot_bars_are_opus_own_when_set_and_said_in_each_why(monkeypatch):
    from meshpipeline.engineer import picture_set as PS
    monkeypatch.setattr(PS, "place", lambda scene, mesh, ref: {"at_mm": [0, 0, 0], "radius_mm": 1.0})
    scene = SimpleNamespace(facts={"faces": [{"id": "F1", "thickness_mm": 2.5}]})
    mesh = SimpleNamespace(facts={"faces": {"F1": {"median": 1.0}},
                                  "growth": {"worst_at": [{"ratio": 1.6, "at_mm": [0, 0, 0], "sizes_mm": [1, 1.6]}]}})
    assert PS.spots(scene, mesh, [], {}, fea=True) == []                   # 2.5 across, 1.6x: under the defaults
    lines = [{"id": "N1", "measure": {"what": "through_wall"}, "at_least": 3},
             {"id": "N2", "measure": {"what": "growth"}, "at_most": 1.5}]
    got = {r["kind"]: r["why"] for r in PS.spots(scene, mesh, lines, {}, fea=True)}
    assert "listed under 3 across: your checklist's bar" in got["thin wall"]
    assert "listed at 1.5 or more: your checklist's bar" in got["growth jump"]
    mesh.facts["growth"]["worst_at"][0]["ratio"] = 2.4
    got = {r["kind"]: r["why"] for r in PS.spots(scene, mesh, [], {}, fea=True)}
    assert "listed at 2 or more: the default, no checklist line sets it" in got["growth jump"]


def test_the_cut_outlines_cells_past_the_products_own_non_orthogonality_limit():
    from meshpipeline.contracts import quality_limits as QL
    from meshpipeline.engineer import cfd_cut as CUT
    assert CUT.NON_ORTHO_LIMIT is QL.NON_ORTHO_LIMIT
    assert "NON_ORTHO_LIMIT = " not in inspect.getsource(CUT)
