# Responsibility: Verify the per-build reviewed flag (clean-out R1, 20 Dec): a mesh is reviewed only when Opus looked at it and decided to deliver it with the checker's own verdict; every rail ending (_force_report steps used, _fallback_end Opus unreachable or out of tools, a salvaged turn), a numbers-only check and a delivery nobody looked at is said and recorded as NOT reviewed, with the mesher it ended on and why - in the words, the ending facts, the record and the result's check. Also Opus names the build it delivers (R6), lifts the no-gain and fold warnings (R7), writes the words before any canned line (R9), and code never cuts its sentences (R10).
# Boundaries: real gmsh builds on synthetic parts; recorded model replies (tests/unit/engineer/recorded.py); no database.
# Collaborates with: engineer/session.py, engineer/checker.py, engines/fea_engineer.py.
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.engineer import session as S

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")

LINE = {"id": "Q1", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"}, "at_most": 0}


def _session(tmp_path, eng, checker=None, **caps):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes, session
    return session(tmp_path, SP.two_blocks(tmp_path), eng, checker or checker_passes(), **caps)


def _plan_and_build(mm=6.0):
    from tests.unit.engineer.recorded import derived
    return reply(("set_size", {"where": ["all"], "size_mm": mm, "sources": {"size_mm": derived(f"{mm} mm")}}),
                 ("state_plan", {"message": f"Blocks at about {mm:g} mm.", "acceptance": [LINE]}), ("build", {}))


def _results(eng: Recorded, name: str) -> list[dict]:
    out = []
    for req in eng.requests:
        for m in req[0]:
            if m.get("role") == "tool" and m.get("name") == name:
                out.append(json.loads(m["content"]))
    return out


def _files_say(tmp_path, s, out):
    """The delivery's files, the result's check and the ledger, written as engines/fea_engineer.drive_with does."""
    from meshpipeline.contracts.workspace import ENGINEER_FILE
    from meshpipeline.engines import fea_engineer as FE
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    unreviewed = dict(s.t.get("unreviewed") or {})
    (ws / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer", "floor": {
        "reviewed": not unreviewed, "checked_in_loop": not unreviewed,
        **({"unreviewed": unreviewed} if unreviewed else {}), "met": True}}}))
    FE.keep_for_ledger(ws, s, out)
    return FE.engineer_results(ws), json.loads((ws / ENGINEER_FILE).read_text())


@gmsh_needed
def test_looked_at_and_decided_with_the_checkers_verdict_is_reviewed(tmp_path):
    from tests.unit.engineer.recorded import decide
    eng = Recorded([_plan_and_build(), reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(("report", {"message": "Delivered: no inverted elements."}))])
    s = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and s.s["builds"]["b1"]["reviewed"] is True and s.reviewed("b1")
    assert "not reviewed" not in " ".join(out.messages) and "unreviewed" not in s.s["turns"][-1]
    assert _results(eng, "decide")[-1]["reviewed"] is True
    res, led = _files_say(tmp_path, s, out)
    assert res["reviewed"] is True and res["check"]["outcome"] == "pass" and led["reviewed"] is True


@gmsh_needed
def test_a_run_that_ends_before_a_decide_shows_opus_the_mesh_and_reviews_it(tmp_path):
    # THE _force_report RAIL: Opus builds, then only looks at the part until the run ends. The mesh that goes out is shown to
    # it with the note it writes its report from, and reviewed: no mesh goes out unseen (the pipeline's step 9)
    eng = Recorded([_plan_and_build()] + [reply(("look_parts", {}))] * 3
                   + [reply(("report", {"message": "Delivered: no inverted elements."}))])
    s = _session(tmp_path, eng, rounds=3)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert out.delivered == "b1" and t["stopped_by"] == "rounds" and s.reviewed("b1") and not t.get("unreviewed")
    note = next(m["content"] for m in eng.requests[-1][0] if m.get("role") == "user"
                and "This run ends here" in str(m.get("content")))
    assert [p["type"] for p in note] == ["text", "image_url"] and "say what is wrong there" in note[0]["text"]
    res, led = _files_say(tmp_path, s, out)
    assert res["reviewed"] is True and led["reviewed"] is True


@gmsh_needed
def test_a_run_that_ends_with_no_picture_to_show_says_the_mesh_was_not_reviewed(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no display")
    monkeypatch.setattr(S, "drawn", broken)
    eng = Recorded([_plan_and_build()] + [reply(("look_parts", {}))] * 3
                   + [reply(("report", {"message": "Delivered and reviewed: no inverted elements."}))])
    s = _session(tmp_path, eng, rounds=3)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert out.delivered == "b1" and t["stopped_by"] == "rounds" and not s.reviewed("b1")
    note = next(m["content"] for m in eng.requests[-1][0] if m.get("role") == "user"
                and "This run ends here" in str(m.get("content")))
    assert "NOT REVIEWED" in note and "the best mesh so far" in note
    said = " ".join(out.messages)
    assert f"This mesh was not reviewed: {S.NOT_LOOKED}" in said and "built as a tetrahedral mesh: the best one this run had when it ended." in said
    assert t["unreviewed"]["build"] == "b1"
    res, led = _files_say(tmp_path, s, out)
    assert res["reviewed"] is False and res["check"]["outcome"] == "note" and led["reviewed"] is False
    assert t["unreviewed"]["said"] in res["check"]["words"]


@gmsh_needed
def test_opus_unreachable_after_a_build_delivers_it_not_reviewed(tmp_path):
    # THE _fallback_end RAIL: a valid build, then the service takes no request any more, not for the ending either (one that is
    # only out of reach is waited for: test_run_ends)
    s = _session(tmp_path, Recorded([_plan_and_build()]))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert out.delivered == "b1" and t["ending_by"] == "code" and not s.reviewed("b1")
    said = " ".join(out.messages)
    # (the mesh by the user's own number, the mesher by the product's name for it: no build id, no tool name)
    assert "This mesh was not reviewed: the service did not take the request, so Opus could not finish reviewing it. " \
        "It is mesh 1, built as a tetrahedral mesh: the best one this run had when it ended." in said and "b1" not in said


@gmsh_needed
def test_no_mesh_is_delivered_before_opus_has_looked_at_it_however_often_it_asks(tmp_path):
    # THE PIPELINE'S STEP 9 (Areen, 22 Dec): it was asked for once, and a second decide went out unseen
    from tests.unit.engineer.recorded import decide
    eng = Recorded([_plan_and_build(), *[reply(decide())] * 4,
                    reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(("report", {"message": "Delivered: no inverted elements."}))])
    s = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    *refused, last = _results(eng, "decide")[-5:]
    assert len(refused) == 4 and all("look at b1 first" in r["refused"] for r in refused)
    assert last["reviewed"] is True and out.delivered == "b1" and s.reviewed("b1")
    assert "not reviewed" not in " ".join(out.messages)


@gmsh_needed
def test_a_mesh_no_picture_can_be_drawn_of_goes_out_with_that_said(tmp_path, monkeypatch):
    from tests.unit.engineer.recorded import decide

    def broken(*a, **k):
        raise RuntimeError("no display")
    monkeypatch.setattr(S, "drawn", broken)
    eng = Recorded([_plan_and_build(), reply(decide()), reply(("look_views", {"build": "b1", "show": ["iso"]})), reply(decide()),
                    reply(("report", {"message": "Delivered: no inverted elements."}))])
    s = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    look = _results(eng, "look_views")[-1]
    assert "no picture of b1 can be drawn (no display)" in look["refused"]
    first, second = _results(eng, "decide")[-2:]
    assert "look at b1 first" in first["refused"]
    assert second["reviewed"] is False and second["not_reviewed_because"] == S.NOT_LOOKED
    assert out.delivered == "b1" and f"This mesh was not reviewed: {S.NOT_LOOKED}" in " ".join(out.messages)


@gmsh_needed
def test_views_that_cannot_be_drawn_show_the_whole_mesh_instead(tmp_path, monkeypatch):
    real = S.EngineerSession._draw_views
    monkeypatch.setattr(S.EngineerSession, "_draw_views", lambda self, bid, show, tag: real(self, bid, show, tag)
                        if show[-1:] == ["iso"] else (_ for _ in ()).throw(ValueError("a face with no triangles")))
    eng = Recorded([_plan_and_build(), reply(("look_views", {"build": "b1", "show": ["F1"]}))], when_empty=reply())
    s = _session(tmp_path, eng)
    asyncio.run(s.turn("blocks about 6 mm"))
    look = _results(eng, "look_views")[-1]
    assert look["views"] and look["views_asked_not_drawn"] == "a face with no triangles" and "b1" in s.t["looked"]


@gmsh_needed
def test_a_numbers_only_check_is_never_reviewed(tmp_path):
    from tests.unit.engineer.recorded import decide
    eng = Recorded([_plan_and_build(), reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(("report", {"message": "Delivered: no inverted elements."}))])
    s = _session(tmp_path, eng, checker=Recorded([]))          # the checker cannot be reached
    out = asyncio.run(s.turn("blocks about 6 mm"))
    got = _results(eng, "decide")[-1]
    assert got["reviewed"] is False and got["not_reviewed_because"] == S.BY_NUMBERS
    assert "numbers only" in got["review"]
    assert S.BY_NUMBERS in " ".join(out.messages) and s.t["unreviewed"]["build"] == "b1"


def test_a_checker_verdict_that_leaves_lines_out_is_not_the_whole_review():
    from meshpipeline.engineer import checker as CHK
    two = [LINE, {**LINE, "id": "Q2", "says": "another"}]
    port = Recorded([reply(("verdict", {"lines": [{"id": "Q1", "pass": True}], "summary": "ok"}))])
    got = asyncio.run(CHK.judge(port, review={}, lines=two, measured={"Q1": 0, "Q2": 0}))
    assert got["by"] == "checker_part" and got["not_judged"] == ["Q2"]
    # reached, but no verdict in any try: said as that, never "could not be reached"
    silent = Recorded([], when_empty=reply(text="hmm"))
    got = asyncio.run(CHK.judge(silent, review={}, lines=[LINE], measured={"Q1": 0}))
    assert got["by"] == "numbers" and "gave no verdict" in got["summary"]


def test_a_line_nothing_measured_is_not_judged_never_passed():
    """clean-out re-audit 8, end_to_end R3: a by-eye line or an unmeasured value the review did not judge is None (not
    judged, listed), never True - whether the review was unreachable or left the line out; the fallback words never
    list it under "Met"."""
    from meshpipeline.engineer import checker as CHK
    eye = {"id": "E1", "says": "smooth at the fillet", "kind": "asked", "measure": {"what": "by_eye"}}
    unreachable = asyncio.run(CHK.judge(Recorded([]), review={}, lines=[LINE, eye], measured={"Q1": 0}))
    assert unreachable["by"] == "numbers" and unreachable["verdicts"] == {"Q1": True, "E1": None}
    assert unreachable["not_judged"] == ["E1"] and unreachable["notes"]["E1"] == CHK.NOT_MEASURED
    port = Recorded([reply(("verdict", {"lines": [{"id": "Q1", "pass": True}], "summary": "ok"}))])
    part = asyncio.run(CHK.judge(port, review={}, lines=[LINE, eye], measured={"Q1": 0}))
    assert part["verdicts"]["E1"] is None and part["not_judged"] == ["E1"]
    # the code's own ending words: a line not judged is said as that, never "Met"
    ns = SimpleNamespace(s={"builds": {"b1": {"engine": "gmsh", "elements": 100, "verdicts": part["verdicts"],
                                              "measured": {"Q1": 0}}}},
                         t={"best": "b1", "lines": [LINE, eye]}, purpose="fea", _unreviewed=lambda bid: None,
                         _floor_said=lambda m: "")
    words = S.EngineerSession._fallback_words(ns, "rounds")
    assert "Met: no inverted elements (0)." in words
    assert "Not judged: smooth at the fillet (not measured)." in words and "smooth at the fillet" not in \
        words.split("Not judged:")[0]


@gmsh_needed
def test_opus_names_the_build_it_delivers(tmp_path):
    from tests.unit.engineer.recorded import decide
    eng = Recorded([
        _plan_and_build(6.0),
        reply(("look_views", {"build": "b1", "show": ["iso"]}), decide("rebuild", "try finer")),
        reply(("set_volume_mesher", {"algorithm": "frontal"}),
              ("build", {})),
        reply(("look_views", {"build": "b1", "show": ["iso"]}),
              ("decide", {**decide()[1], "build": "b1", "why": "b1 is the one I want"})),
        reply(("report", {"message": "Delivered: no inverted elements."}))])
    s = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and s.t["decided"] == "b1" and s.reviewed("b1")
    got = _results(eng, "decide")[-1]
    assert [b["build"] for b in got["builds_this_turn"]] == ["b1", "b2"]


def test_a_named_build_that_is_not_this_turns_is_refused(tmp_path):
    s = SimpleNamespace(s={"builds": {"b1": {"ok": True}, "b2": {"ok": False}}, "delivered": None},
                        t={"builds": ["b1", "b2"], "best": "b1"})
    s._builds_this_turn = lambda: []
    assert "not a build of this turn" in S.EngineerSession._choose(s, "b9")["refused"]
    assert "made no mesh" in S.EngineerSession._choose(s, "b2")["refused"]


def test_the_fold_warning_is_opus_to_lift(tmp_path):
    s = _session(tmp_path, Recorded([]))
    faces = [{"id": "F1", "outward_normal": [0.0, 0.0, 1.0]}, {"id": "F2", "outward_normal": [0.0, 0.0, -1.0]}]
    s._ensure_scene = lambda: SimpleNamespace(facts={"faces": faces})
    s.t = {"warnings": []}
    got = s._t_set_mesh_faces_as_one({"faces": ["F1", "F2"]}, S.TurnOutcome())
    assert "even_so" in got["refused"]
    s._add = lambda c: {"set": c["op"]}
    got = s._t_set_mesh_faces_as_one({"faces": ["F1", "F2"], "even_so": "the sliver is tiny"}, S.TurnOutcome())
    assert got["set"] == "mesh_faces_as_one" and "face opposite ways" in got["warned"]
    assert s.t["even_so"][-1]["why"] == "the sliver is tiny"


def test_a_card_claim_is_sent_back_and_never_cut(tmp_path):
    s = SimpleNamespace(s={"delivered": None}, t={}, session_id="s1", _change_waits=lambda: False,
                        _card_waits=lambda: False)
    words = "Done. A fourth mesh is on the card now."
    for _ in range(S.CARD_REFUSALS):
        refused, _sent = S.EngineerSession._card_said(s, words, "")
        assert refused and "no card is up" in refused["refused"]
    assert S.EngineerSession._card_said(s, words, "") == (None, words)
    assert s.t["unchecked_cards"][-1]["sent"] == words


@gmsh_needed
def test_a_reply_is_asked_about_once_and_the_answer_to_that_goes_out(tmp_path):
    good = "I'd keep the sizes you have; tell me what to change and I'll measure it."
    s = _session(tmp_path, Recorded([reply(("reply", {"message": "Use 1.75 mm everywhere."})), reply(("reply", {"message": good}))]))
    out = asyncio.run(s.talk("what size would you use?"))
    assert out.messages == [good] and "unchecked_numbers" not in s.s["turns"][-1]


def test_a_salvaged_turn_is_not_reviewed(tmp_path):
    from meshpipeline.engines.fea_engineer import salvage_turn
    mesh = tmp_path / "b3.msh"
    mesh.write_text("$MeshFormat")
    s = _session(tmp_path, Recorded([]))
    s.s["builds"]["b3"] = {"ok": True, "mesh_path": str(mesh), "engine": "gmsh", "controls": []}
    s.t = {"best": "b3", "builds": ["b3"]}
    out = salvage_turn(s)
    assert out.delivered == "b3" and s.t["unreviewed"]["build"] == "b3"
    assert "This mesh was not reviewed: a fault on our side stopped the run" in out.messages[0]


@gmsh_needed
def test_steps_used_up_with_no_mesh_reports_what_stopped_and_delivers_nothing(tmp_path):
    # THE _force_report RAIL OVER NO MESH (22 Dec): nothing is built in Opus's place; Opus writes what stopped, and where
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes
    from tests.unit.engineer.test_older_routes_safety_mesh import _NothingPlannedBuilds

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = _NothingPlannedBuilds(GmshFea(SP.two_blocks(tmp_path)))
    eng = Recorded([_plan_and_build()] + [reply(("look_parts", {}))] * 3
                   + [reply(("report", {"message": "Nothing I planned built."}))])
    s = S.EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": route}, engineer=eng,
                          checker=checker_passes(), caps=S.Caps(rounds=3))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    t = s.s["turns"][-1]
    assert [b for b, _c in route.got] == ["b1"] and not out.delivered and not out.mesh_path and "unreviewed" not in t
    note = next(m["content"] for m in eng.requests[-1][0] if m.get("role") == "user"
                and "This run ends here" in str(m.get("content")))
    assert "why no closer mesh could be made" in note and "the volume could not be meshed" in note
    assert "Nothing I planned built." in " ".join(out.messages)


def test_a_study_workers_not_reviewed_line_survives_the_cell_cap():
    # FAMILY AND STUDY WORKERS INHERIT THE FLAG (application/study_workers.engineer_runner: an unreviewed build is
    # "not_reviewed" with the plain line as its caveat, never "notes"); the cell cap's caveat is added, never in its
    # place, and the cap never turns it into "notes"
    from meshpipeline.application.study_workers import held_to_ceiling
    got = held_to_ceiling({"status": "not_reviewed", "caveat": "This mesh was not reviewed.",
                           "facts": {"cells": 100}}, 10)
    assert got["status"] == "not_reviewed"
    assert got["caveat"].startswith("This mesh was not reviewed.") and "cell ceiling of 10" in got["caveat"]


@gmsh_needed
def test_plain_text_delivered_after_the_nudges_run_out_is_held_to_the_reports_checks(tmp_path):
    """clean-out re-audit 8, end_to_end R6: Opus must report and answers in plain text past its nudges. That text is
    the delivery only if it passes the report's own checks; an internal build id (or a number not in the record) is
    told to Opus, and what it then writes goes."""
    from tests.unit.engineer.recorded import decide
    raw = "Done: b1 is delivered with 98765 elements."
    eng = Recorded([_plan_and_build(), reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(text=raw), reply(text=raw), reply(text=raw),
                    reply(("report", {"message": "Delivered: the blocks, with no inverted elements."}))])
    s = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    said = " ".join(out.messages)
    assert out.delivered == "b1" and raw not in said and "98765" not in said
    assert "Delivered: the blocks, with no inverted elements." in said and s.t["ending_by"] == "engineer"


@gmsh_needed
def test_plain_text_that_passes_the_reports_checks_is_delivered_as_written(tmp_path):
    from tests.unit.engineer.recorded import decide
    raw = "Delivered: the blocks, with no inverted elements."
    eng = Recorded([_plan_and_build(), reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(text=raw), reply(text=raw), reply(text=raw)])
    s = _session(tmp_path, eng)
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert out.delivered == "b1" and raw in out.messages and s.t["ending_by"] == "engineer"
