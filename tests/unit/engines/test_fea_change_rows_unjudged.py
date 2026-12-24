"""A line the engineer locked for what the user asked, that nothing measured on the delivered mesh (no checker verdict,
no number), is "unconfirmed" - never "done" and never "does not meet it" (wave 9 E R3, fea_engineer._change_rows)."""
from meshpipeline.engines import fea_engineer as FE


def _turn(*ids):
    return {"lines": [{"id": i, "kind": "asked", "source": "words", "says": f"line {i}", "measure": {"what": "size", "where": []},
                       "at_most": 2.0} for i in ids], "picks": []}


def test_a_line_nothing_measured_is_unconfirmed_and_the_others_keep_their_verdicts():
    build = {"verdicts": {"a": True, "b": False}, "measured": {"a": 1.0, "b": 3.0}}
    words, marks = FE._change_rows({}, _turn("a", "b", "c"), build)
    assert marks == []
    assert [r["status"] for r in words] == ["done", "not_done", "unconfirmed"]
    assert "not measured" in words[2]["said"] and "does not meet" not in words[2]["why"]


def test_a_number_opus_chose_is_never_said_as_asked_and_a_line_is_only_its_own_marks():
    """With one mark every line read as that mark's, and a miss said "the report says the closest thing done" whatever it said."""
    state = {"user_notes": [{"change_of": "J", "text": "finer round this hole", "mark": {"ordinal": 1, "center_m": [0, 0, 0], "radius_m": 0.01}}]}
    turn = {"picks": [{"said_with": "finer round this hole", "face": "F7"}],
            "lines": [{"id": "a", "kind": "asked", "source": "plan", "says": "0.8 mm at the hole", "measure": {"what": "size", "where": ["F7"]}, "at_most": 0.8},
                      {"id": "b", "kind": "asked", "source": "words", "says": "3 mm on the part", "measure": {"what": "size", "where": ["P1"]}, "at_most": 3.0}]}
    build = {"verdicts": {"a": False, "b": True}, "measured": {"a": 1.1, "b": 2.9}, "review": {"notes": {"a": "the hole's own edges are 1.1 mm long"}}}
    words, marks = FE._change_rows(state, turn, build)
    assert [r["said"].split(":")[0] for r in words] == ["You asked for 3 mm on the part"]
    assert [(r["ordinal"], r["status"], r["said"].split(":")[0], r["why"]) for r in marks] == [
        (1, "not_done", "0.8 mm at the hole, as planned for this", "the hole's own edges are 1.1 mm long")]
