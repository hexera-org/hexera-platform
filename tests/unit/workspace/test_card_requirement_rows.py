# Responsibility: Verify the plan card carries every requirement the user gave, a row each in their own words (18 Dec:
#   the card is the only place the list shows): Opus's commands whose numbers the user said, labelled by the place (a
#   named group, the whole part) or by what they set; the notes the user typed, under the faces picked with them; the
#   part's unit. A note an Opus row already quotes is not listed twice.
from __future__ import annotations

from types import SimpleNamespace

from meshpipeline.application import card_press as CP
from meshpipeline.application import engineer_chat as EC


def _user(quote: str) -> dict:
    return {"from": "user", "quote": quote}


def test_each_command_the_user_said_is_a_row_in_their_words():
    controls = [
        {"op": "group", "name": "holes", "faces": ["F3", "F4"]},
        {"op": "size", "where": ["F3", "F4"], "size_mm": 0.5, "sources": {"size_mm": _user("12 elements around each")}},
        {"op": "size", "where": ["all"], "size_mm": 4, "sources": {"size_mm": {"from": "derived", "how": "a tenth"}}},
        {"op": "count_target", "elements": 30000, "sources": {"elements": _user("under 30,000 cells")}},
        {"op": "layers", "where": ["wall"], "count": 3, "sources": {"count": _user("3 layers")}},
        {"op": "layers", "where": ["wall"], "count": 5, "sources": {"count": _user("make it 5 layers")}},
    ]
    assert EC.requirement_rows(controls) == [["Holes", "12 elements around each"],
                                             ["Element target", "under 30,000 cells"],
                                             ["Wall", "make it 5 layers"]]


def test_the_count_target_is_a_target_in_the_job_s_noun():
    """engineer R3 (wave 11, decision 13): count_target is a target Opus aims at, never a "limit"; its noun follows the
    job - elements on FEA, cells on CFD."""
    ask = [{"op": "count_target", "elements": 150000, "sources": {"elements": _user("about 150k")}}]
    assert EC.requirement_rows(ask, "fea") == [["Element target", "about 150k"]]
    assert EC.requirement_rows(ask, "cfd") == [["Cell target", "about 150k"]]
    assert EC.requirement_rows(ask, "cfd_external") == [["Cell target", "about 150k"]]


def _card_rows(monkeypatch, purpose: str, s: dict) -> list:
    import time

    from meshpipeline.application import card_rule as CR
    put: list = []
    monkeypatch.setattr(CR, "front", lambda sid: None)
    monkeypatch.setattr(CR, "put_up", lambda sid, kind, *a, rows=None, **k: put.append(rows))
    EC._plan_card("s1", SimpleNamespace(purpose=purpose, s={"plan_to_build": True, "card_plan": "2 mm tets",
                                                             "engine": "gmsh", "controls": [], **s},
                                        t={"plan_given": True}), time.time())
    assert len(put) == 1
    return put[0]


def test_the_expected_count_row_follows_the_job(monkeypatch):
    """engineer R3: the plan card's estimate says elements on an FEA solid and cells on a flow."""
    measured = {"expect_elements": (100000, 300000),
                "expect_count": {"elements": 210000, "low": 150000, "high": 280000}}
    assert ["Expected elements", "about 210,000 (likely 150,000 to 280,000)"] in _card_rows(monkeypatch, "fea", measured)
    assert ["Expected cells", "about 210,000 (likely 150,000 to 280,000)"] in _card_rows(monkeypatch, "cfd", measured)
    ranged = {"expect_elements": (100000, 300000)}
    assert ["Expected elements", "about 100,000 to 300,000"] in _card_rows(monkeypatch, "fea", ranged)
    assert ["Expected cells", "about 100,000 to 300,000"] in _card_rows(monkeypatch, "cfd", ranged)


def test_no_user_words_no_rows():
    assert EC.requirement_rows([{"op": "growth", "rate": 1.2, "sources": {"rate": {"from": "measured", "look": "L1"}}},
                                "junk", None]) == []


def test_the_notes_and_the_unit_are_rows_the_card_does_not_have_already(monkeypatch):
    from meshpipeline.application import engineer_part
    monkeypatch.setattr(engineer_part, "bound_unit", lambda sid: {"unit": "mm", "scale_to_metres": 0.001})
    session = SimpleNamespace(id="s1", geometry_interpretation_id="i1", user_notes=[
        {"text": "12 elements around each", "source": "chat", "faces": [{"id": "F3", "label": "Hole 1"}]},
        {"text": "keep the fillets smooth", "source": "chat", "faces": [{"id": "F7", "label": "fillet"}]},
        {"text": "no tets please", "source": "chat"},
        {"text": "team rule", "source": "team_settings"},
    ])
    rows = [["Plan", "2 mm tets"], ["Holes", "12 elements around each"]]
    assert CP.said_rows(session, rows) == [["Fillet", "keep the fillets smooth"], ["Your note", "no tets please"],
                                           ["Unit", "millimetres"]]


def test_no_unit_bound_no_unit_row(monkeypatch):
    session = SimpleNamespace(id="s1", geometry_interpretation_id=None, user_notes=[])
    assert CP.said_rows(session, []) == []
