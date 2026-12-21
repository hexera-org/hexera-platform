"""A line the engineer locked for what the user asked, that nothing measured on the delivered mesh (no checker verdict,
no number), is "unconfirmed" - never "done" and never "does not meet it" (wave 9 E R3, fea_engineer._change_rows)."""
from meshpipeline.engines import fea_engineer as FE


def _turn(*ids):
    return {"lines": [{"id": i, "kind": "asked", "says": f"line {i}", "measure": {"what": "size", "where": []},
                       "at_most": 2.0} for i in ids], "picks": []}


def test_a_line_nothing_measured_is_unconfirmed_and_the_others_keep_their_verdicts():
    build = {"verdicts": {"a": True, "b": False}, "measured": {"a": 1.0, "b": 3.0}}
    words, marks = FE._change_rows({}, _turn("a", "b", "c"), build)
    assert marks == []
    assert [r["status"] for r in words] == ["done", "not_done", "unconfirmed"]
    assert "not measured" in words[2]["said"] and "does not meet" not in words[2]["why"]
