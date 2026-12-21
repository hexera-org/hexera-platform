# Responsibility: Verify NOTE-24: an element or cell count typed at the plan step ("keep it under 1.5 million
#       elements") is a row of the checklist on the solid, shell and flow meshes, the reply says it plainly (model-written
#       under the guard, with a code fallback), a clash with typed sizes is told without promising the count, a count
#       question stays a question and a size stays a size.
from __future__ import annotations

import pytest

from meshpipeline.agents.intake import plan_reply as PR
from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.application import part_matches as PM
from meshpipeline.contracts import user_notes as UN

#: (as typed, the bound, the whole number, the number as typed)
PHRASES = [
    ("keep it under 1.5 million elements", "ceiling", 1_500_000, "1.5 million"),
    ("about 800k elements", "target", 800_000, "800k"),
    ("at least 2 million cells", "floor", 2_000_000, "2 million"),
    ("max 500,000 elements", "ceiling", 500_000, "500,000"),
]
#: the routes at the plan step: the solid and the shell mesh share the FEA checklist; the flow mesh says "cells"
ROUTES = [("fea solid", False, "elements"), ("fea shell", False, "elements"), ("flow", True, "cells")]


@pytest.mark.parametrize("text,what,value,typed", PHRASES)
def test_a_count_in_the_words_is_read_with_its_bound_and_its_number_as_typed(text, what, value, typed):
    got = PT.count_asks(text)
    assert [(c["what"], c["value"], c["typed"]) for c in got] == [(what, value, typed)]


@pytest.mark.parametrize("text", ["3 mm elements", "2 elements through the wall", "700k-1.5M elements",
                                  "between 1 and 2 million elements", "how many elements will this be?"])
def test_a_size_a_small_number_a_range_and_a_question_are_no_count(text):
    assert PT.count_asks(text) == []


def test_a_count_question_stays_a_question_and_a_size_stays_a_size():
    assert PT.reading("how many elements will this be?") == PT.QUESTION
    assert PT.reading("3 mm elements") == PT.NOTE and PT.count_asks("3 mm elements") == []


def _notes(*texts):
    return UN.clean([UN.make(t, source=UN.SOURCE_CHAT, turn=i + 1) for i, t in enumerate(texts)])


def _view(notes, *, flow, rows=()):
    got = PM.with_counts({"status": "done", "rows": list(rows), "unsure": []}, notes, flow=flow)
    return {**got, **({"flow": True} if flow else {})}


@pytest.mark.parametrize("route,flow,noun", ROUTES)
@pytest.mark.parametrize("text,what,value,typed", PHRASES)
def test_a_count_is_a_checklist_row_and_the_reply_says_it(monkeypatch, route, flow, noun, text, what, value, typed):
    notes = _notes(text)
    view = _view(notes, flow=flow)
    nid = str(UN.own_notes(notes)[-1]["id"])
    (row,) = view["rows"]
    assert row["note"] == nid and row["parts_text"] == "the whole mesh" and row["count"]["value"] == value
    assert row["size"] == f"{PT._C_CARD[what]} {typed} {noun}"
    plain = PT.reply_for(notes[-1], view, note_id=nid)
    assert plain == {"ceiling": f"The mesh stays under {typed} {noun}.", "floor": f"The mesh gets at least {typed} {noun}.",
                     "target": f"The mesh aims for about {typed} {noun}."}[what], route
    assert PT.NOT_READ not in plain and "couldn't" not in plain


def test_the_newest_note_that_states_a_count_gives_the_row(monkeypatch):
    view = _view(_notes("about 800k elements", "finer at the holes", "max 500,000 elements"), flow=False)
    assert [r["size"] for r in view["rows"]] == ["at most 500,000 elements"]


def _sized(nid="n0"):
    return {"note": nid, "quote": "use 3 mm everywhere", "words": "use 3 mm everywhere", "size": "3 mm",
            "parts": [], "parts_text": "the whole model"}


@pytest.mark.parametrize("flow,wins", [(False, "your sizes win"), (True, "the count comes first")])
def test_a_count_beside_a_typed_size_is_told_which_wins_and_never_promised(monkeypatch, flow, wins):
    notes = _notes("use 3 mm everywhere", "keep it under 1.5 million elements")
    nid = str(UN.own_notes(notes)[-1]["id"])
    view = _view(notes, flow=flow, rows=[_sized(str(UN.own_notes(notes)[0]["id"]))])
    plain = PT.reply_for(notes[-1], view, note_id=nid)
    assert plain.startswith("The mesh stays under 1.5 million") and wins in plain and "result will say" in plain
    f = PR.facts(notes[-1], view, note_id=nid)
    assert f["count_may_not_hold"] and f["already_on_the_checklist"][0]["what"] == "3 mm elements"


def _count_facts(text="keep it under 1.5 million elements"):
    notes = _notes(text)
    nid = str(UN.own_notes(notes)[-1]["id"])
    view = _view(notes, flow=False)
    return notes[-1], view, nid, PR.facts(notes[-1], view, note_id=nid)


def test_the_count_facts_carry_the_bound_and_the_number_as_typed():
    _note, _view_, _nid, f = _count_facts()
    assert f["applied"][0]["count"] == {"bound": "at most", "number_as_typed": "1.5 million", "noun": "elements"}


