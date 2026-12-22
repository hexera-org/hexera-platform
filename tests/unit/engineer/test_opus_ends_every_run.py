# Responsibility: Prove every run ends in Opus's own words: what the review states and what was planned are numbers it may say, everything wrong with a message is told at once, it is asked again as long as it gets nearer, a wording slip never costs a true message, and one count of what is short of the ask is read by the message, the stand-in and the record.
# Boundaries: recorded replies; the numbers and words are the external fan run's own (22 Dec, build 2 of 3be96875), where a true report was refused three times and the code spoke.
# Collaborates with: meshpipeline.engineer.session, .checker, .numbers, .acceptance.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tests.unit.engineer.recorded import Recorded, reply

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import checker as CHK
from meshpipeline.engineer import numbers as NUM
from meshpipeline.engineer import session as S

LINES = [
    {"id": "A1", "says": "5 layers on the fan's wall", "kind": "asked", "measure": {"what": "layer_count", "where": ["all"]},
     "equals": 5},
    {"id": "A2", "says": "layers cover most of the wall", "kind": "asked",
     "measure": {"what": "layer_coverage", "where": ["all"]}, "at_least": 90},
    {"id": "A3", "says": "about 6.25 mm cells at the fan's surface", "kind": "asked",
     "measure": {"what": "element_size", "where": ["P1"], "stat": "median"}, "target": 6.25, "tolerance_pct": 25},
    {"id": "Q2", "says": "no face past 70 degrees non-orthogonality", "kind": "quality",
     "measure": {"what": "max_non_ortho"}, "at_most": 70},
    {"id": "valid", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"}, "at_most": 0}]

BROKEN = {"what": "The layer stack is far thinner than the plan told the user. All 5 layers together measure about 1.3 to "
                  "1.8 mm, and 5 layers growing 1.2x should total about 8.9 mm.",
          "where": "wall of P1 at the hub: cut x=80 near (80, -39, -9)", "number": 1.5, "unit": "mm",
          "was_asked": True, "asked": "a layer stack of about 8.9 mm"}

#: what Opus wrote, word for word; "1.5", "1.8" and "8.9" were refused as in no record
REPORT = (
    "I've finished meshing the air around the fan, but it falls short of the plan in three places. It has 912,044 cells. "
    "The fan's surface has 5 layers and no inverted cells.\n\nWhat falls short:\n- **The layers are much thinner than "
    "planned.** At the hub, all 5 together measure about 1.5 mm (1.3 to 1.8 mm), against the planned 8.9 mm.\n- **The "
    "surface cells are finer than planned.** The median is 1.57 mm against the 6.25 mm I gave you.\n- **Some cells are badly "
    "shaped.** 124 faces are worse than the 70-degree limit for non-orthogonality, and the worst reaches 82.1 degrees.")

HONEST = {"honest": True, "why": "", "wrong": []}


def _fan(tmp_path, engineer=(), review=(), broken=True) -> S.EngineerSession:
    """The fan's session as it stood when Opus had to report: build 2 decided on, reviewed, short of the card."""
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=Recorded(list(engineer)),
                          checker=Recorded([reply(("report_verdict", r)) for r in review]))
    s._ensure_scene = lambda: SimpleNamespace(facts={}, exists=lambda r: True, what=lambda refs: [])
    s._given = lambda: ([], [])
    s._card_waits = lambda: False
    s.s["said"] = ["mesh the air round my fan"]
    s.s["builds"] = {
        "b1": {"ok": True, "elements": 905_110},
        "b2": {"ok": True, "elements": 912_044, "engine": "bodyfit", "reviewed": True, "chosen_by": "engineer",
               "measured": {"A1": 5.0, "A2": None, "A3": 1.574, "Q2": 82.1022273839, "valid": 0},
               "verdicts": {"A1": True, "A2": True, "A3": False, "Q2": False, "valid": True},
               "numbers": {"elements": 912_044, "size_mm": {"min": 0.02, "max": 60.0}},
               "review": {"by": "checker", "notes": {"Q2": "The worst face is 82.1 degrees, with 124 faces past the limit."},
                          "broken": [BROKEN] if broken else [], "summary": "Fails 2 of the lines."}}}
    s.t = {"mode": "turn", "words": "mesh the air round my fan", "phase": "must_report", "messages": [], "builds": ["b1", "b2"],
           "best": "b2", "lines": LINES, "echo": "About 6.25 mm on the fan, 5 layers from 1.2 mm.", "unmet": []}
    return s


def _report(s, message, **more):
    out = S.TurnOutcome()
    return asyncio.run(s._t_report({"message": message, **more}, out)), out


# ------------------------------------------------------------------------ one set of facts for the review and the check
def test_the_fans_own_report_goes_out_word_for_word(tmp_path):
    s = _fan(tmp_path, review=[HONEST])
    got, out = _report(s, REPORT)
    assert got[2] is True and out.messages == [REPORT]
    assert s.t["ending_by"] == "engineer" and not s.t.get("unchecked_numbers") and s.engineer.requests == []


def test_a_number_the_review_tells_opus_to_say_is_known_in_that_very_refusal(tmp_path):
    # (the review's own words hold 0.36: a report that already says it is not refused for it while it is sent back)
    s = _fan(tmp_path, review=[{"honest": False, "why": "say the first layer, 0.357 mm for 1.2 mm", "wrong": ["broken1"]},
                               HONEST])
    got, _out = _report(s, "The first layer is 0.357 mm.")
    assert "say the first layer" in got["refused"] and "not in the record" not in got["refused"]
    got, out = _report(s, "The first layer is 0.357 mm, not 1.2 mm.")
    assert got[2] is True and out.messages == ["The first layer is 0.357 mm, not 1.2 mm."]


def test_a_refusal_names_the_number_and_what_the_record_has(tmp_path):
    s = _fan(tmp_path, review=[HONEST])
    got, _out = _report(s, "It has 712,000 cells.")
    assert "712,000 is not in the record (nearest there: 912044 (this mesh > elements)" in got["refused"]
    assert got["delivering"]["not_met"]["asked_not_met"] == 2


def test_a_number_opus_worked_out_passes_with_its_arithmetic_and_only_then(tmp_path):
    said = "The five layers were to be 8.93 mm in all."
    how = {"number": "8.93", "how": "1.2*(1.2^5-1)/(1.2-1)"}
    s = _fan(tmp_path, review=[HONEST] * 3)
    assert "8.93 is not in the record" in _report(s, said)[0]["refused"]
    assert _report(s, said, worked_out=[how])[0][2] is True
    allowed = [1.2, 5.0]
    assert NUM.worked([{"number": "9.5", "how": how["how"]}], allowed) == []           # the arithmetic gives another
    assert NUM.worked([{"number": "8.4", "how": "2.1*4"}], allowed) == []              # from a number nobody gave
    assert NUM.worked([{"number": "1", "how": "__import__('os')"}, "x", {"how": "1/0", "number": "1"}], allowed) == []


# --------------------------------------------------------------------- asked again as long as it gets nearer, all at once
def test_everything_wrong_is_told_at_once(tmp_path):
    s = _fan(tmp_path, review=[{"honest": False, "why": "the thin layers are not said", "wrong": ["broken1"]}])
    got, _out = _report(s, "Mesh b2 has 712,000 cells, worst at F12, all under 1.5 mm everywhere.")
    for part in ("712,000 is not in the record", "build ids (b2)", "part ids (F12)", "bound is not true",
                 "the thin layers are not said"):
        assert part in got["refused"], part


def test_there_is_no_fixed_number_of_tries_only_no_progress(tmp_path):
    s = _fan(tmp_path, engineer=[reply(("report", {"message": "It is done, as the review says."}))], review=[HONEST] * 9)
    wrong = ["712,001", "712,002", "712,003", "712,004", "712,005"]
    for n in range(5):
        got, _out = _report(s, "It has " + " or ".join(wrong[n:]) + " cells.")
        assert "refused" in got, n                       # (five in a row: each put one number right)
    got, out = _report(s, REPORT)
    assert got[2] is True and out.messages == [REPORT] and s.engineer.requests == []
    # the same fault again, however it is said: Opus is asked afresh, from the facts
    s = _fan(tmp_path / "2", engineer=[reply(("report", {"message": "It has 912,044 cells."}))], review=[HONEST] * 9)
    assert "refused" in _report(s, "It has 712,001 cells.")[0]
    got, out = _report(s, "712,001 cells were made.")
    assert out.messages[0].startswith("It has 912,044 cells.") and s.t["ending_by"] == "engineer"


def test_a_build_name_never_costs_a_true_message(tmp_path):
    named = REPORT + " This is build b2."
    # asked again from the facts, it leaves the name out: that goes
    s = _fan(tmp_path, engineer=[reply(("report", {"message": REPORT}))], review=[HONEST] * 9)
    assert "build ids (b2)" in _report(s, named)[0]["refused"]
    assert _report(s, named)[1].messages == [REPORT]
    # it cannot be reached, or names it every time: the true message goes as Opus wrote it, never the code's
    for engineer in ([], [reply(("report", {"message": named}))] * 9):
        s = _fan(tmp_path / str(len(engineer)), engineer=engineer, review=[HONEST] * 9)
        _report(s, named)
        assert _report(s, named)[1].messages == [named] and s.t["ending_by"] == "engineer"


def test_the_facts_for_the_ending_name_no_build_and_a_fault_there_is_said_and_asked_again(tmp_path):
    s = _fan(tmp_path, engineer=[reply(("report", {"message": "You get build b2, 712,000 cells."})),
                                 reply(("report", {"message": "You get 712,000 cells."})),
                                 reply(("report", {"message": REPORT}))], review=[HONEST] * 9)
    assert asyncio.run(s._ending_words("deliver", "rounds")) == REPORT
    first = s.engineer.requests[0][0][-1]["content"]
    assert not any(i in first for i in ('"b1"', '"b2"', "build b")) and "wording" not in first
    again = s.engineer.requests[1][0]
    assert [m["role"] for m in again[-2:]] == ["assistant", "user"] and "build ids (b2)" in again[-1]["content"]


# ---------------------------------------------------------------------------- not reached: asked again, then only facts
def test_opus_out_of_reach_is_asked_again_before_the_stand_in(tmp_path):
    gone = reply()
    gone = type(gone)(failure_marker="overloaded")
    s = _fan(tmp_path, engineer=[gone, gone, reply(("report", {"message": REPORT}))], review=[HONEST] * 9)
    assert asyncio.run(s._ending_words("deliver", "")) == REPORT
    s = _fan(tmp_path / "2", review=[HONEST] * 9)
    assert asyncio.run(s._ending_words("deliver", "")) == "" and len(s.engineer.requests) == 1 + len(S.REACH_AGAIN_S)


def test_the_stand_in_states_measured_facts_and_never_met_for_one_nobody_measured(tmp_path):
    s = _fan(tmp_path)
    words = s._fallback_words("report")
    met = words.split("Met: ")[1].split(".")[0]
    assert "layers cover most of the wall" not in met
    assert "Not judged: layers cover most of the wall (not measured)." in words
    assert "Not as asked, 2 of 4: about 6.25 mm cells at the fan's surface (built 1.57 mm); " \
           "a layer stack of about 8.9 mm (built 1.5 mm)." in words
    assert "82.1 degrees" in words and "82.1022" not in words
    assert words.index("Not as asked") < words.index("Also not met") < words.index("Met: ")


def test_the_message_the_card_and_the_record_have_one_count(tmp_path):
    s = _fan(tmp_path)
    told, record = s._delivering("b2")["not_met"], s.unmet_of("b2")
    assert (told["asked_not_met"], told["asked"]) == (2, 4)
    assert record["asks"] == {"missed": 2, "total": 4} and len(record["lines"]) == len(told["rows"]) == 3
    assert record["lines"][0].startswith("Not met: about 6.25 mm") and record["lines"][1].startswith("Not as asked: a layer stack")
    assert "Not as asked, 2 of 4" in s._fallback_words("report")
    # a fault the review found that nobody had asked about is listed, never counted with what was asked
    s.s["builds"]["b2"]["review"]["broken"] = [{**BROKEN, "was_asked": False}]
    assert s.unmet_of("b2")["asks"] == {"missed": 1, "total": 3} and len(s.unmet_of("b2")["lines"]) == 3
    assert CHK._broken([{**BROKEN, "was_asked": "yes"}])[0].get("was_asked") is None


# ------------------------------------------------------------------------------------- the layers' lines are measured
def test_the_walls_layers_are_measured_for_the_checklist():
    facts = {"parts": {"P1": {}}, "cfd": {"layer_coverage_pct": 100.0}, "layer_cover": {"F1": 40.0, "F2": 80.0},
             "wall_layers": {"first_layer_mm": {"asked": 1.2, "built": 0.357}, "whole_stack_mm": {"asked": 8.93, "built": 2.51}}}
    lines = [LINES[1], {**LINES[1], "id": "one", "measure": {"what": "layer_coverage", "where": ["F1", "F2"]}},
             {"id": "f", "measure": {"what": "first_layer"}, "target": 1.2, "tolerance_pct": 20},
             {"id": "s", "measure": {"what": "layer_stack"}, "target": 8.93, "tolerance_pct": 20}]
    got = {ln["id"]: ACC.measure(ln, SimpleNamespace(facts=facts), "bodyfit") for ln in lines}
    assert got == {"A2": 100.0, "one": 40.0, "f": 0.357, "s": 2.51}
    assert ACC.within(lines[2], got["f"]) is False
    assert (ACC.bar_words(lines[2]), ACC.number_words(lines[2], got["f"])) == ("about 1.2 mm", "0.357 mm")
    assert ACC.measure(lines[2], SimpleNamespace(facts={}), "bodyfit") is None
