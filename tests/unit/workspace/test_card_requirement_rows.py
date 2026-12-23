# Responsibility: Verify what the plan card says beside its form: Opus's own line, never an expected count; and, on an
#   older route's card, the notes the user typed, under the faces picked with them, and the part's unit. A note a row
#   already quotes is not listed twice.
from __future__ import annotations

from types import SimpleNamespace

from meshpipeline.application import card_press as CP
from meshpipeline.application import engineer_chat as EC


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


def test_the_card_never_says_an_expected_count(monkeypatch):
    """No element estimate (Areen, 21 Dec): whatever a session still holds, the plan card says no expected count."""
    measured = {"expect_elements": (100000, 300000),
                "expect_count": {"elements": 210000, "low": 150000, "high": 280000}}
    for purpose in ("fea", "cfd"):
        rows = _card_rows(monkeypatch, purpose, measured)
        assert not [r for r in rows if str(r[0]).startswith("Expected")], rows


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
