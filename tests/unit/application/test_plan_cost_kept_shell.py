# Responsibility: Verify NOTE-26 on the only parts the stage sizes (geometry_check.rule_sizing_due: a shell or shell +
#       solid off Opus's part, wave 13 decision 7): a reading's cost on a stage-sized part that is no mix is the shell
#       plan's own count, never the solid planner's - also for a shell the stage settled whose check holds no shell
#       word (before, that part's count line said the all-solid plan's elements, a mesh no kept run makes).
# Boundaries: unit-level: the check, the measurement, the solid costing and the shell count are stood in for (the
#       planners have their own tests); the stage's settled shell is kept_part's.
from __future__ import annotations

from tests.unit.agents.intake import kept_part as KP

from meshpipeline.application import fea_check as FC
from meshpipeline.application import geometry_check as GC
from meshpipeline.application import plan_cost as PC

SID = "kept-shell-1"
SECTION = {"status": "used", "entries": [{"phrase": 1, "ask": "size", "min_mm": 3.0, "max_mm": 3.0,
                                          "parts": ["Part_1"], "quote": "3 mm elements"}]}


def _wire(monkeypatch, facts: dict) -> list:
    """The check (sized, with `facts`), the stage's settled shell and the costing's own steps; returns the shell
    counts asked for (nothing typed, then with what was typed)."""
    KP.settle_a_shell(monkeypatch)
    monkeypatch.setattr(GC, "read_check", lambda sid: {"source": {"x": 1},
                                                       "facts": {FC.PLAN_FACT_KEY: {"sized": True}, **facts}})
    monkeypatch.setattr(PC, "mix_of", lambda sid: None)
    monkeypatch.setattr(PC, "_measured", lambda sid, stored, work: ({"faces": {}}, None, 0.2, ""))
    monkeypatch.setattr(FC, "_kept_plans", lambda sid: {})
    monkeypatch.setattr(PC, "costed", lambda *a, **k: {
        "rule": PC.RULE, "before": {"elements": 800_000}, "after": {"elements": 1_000_000, "plan": {}},
        "factor": 1.25, "bigger_machine": True, "ai_args": "{}", "floor": False, "seconds": 0.1})
    asked: list = []

    def _shell(sid, requirements=None, target=None):
        asked.append(requirements)
        return {"elements": 548 if len(asked) == 1 else 2114}        # nothing typed first, then with the words
    monkeypatch.setattr(PC, "shell_planned", _shell)
    return asked


def test_a_settled_shell_with_no_shell_word_is_costed_as_the_shell(monkeypatch):
    asked = _wire(monkeypatch, {})
    got = PC.for_reading(SID, SECTION, [{"id": "n1", "text": "3 mm elements", "source": "chat"}])
    assert got is not None and len(asked) == 2
    assert got["after"]["elements"] == 2114 and got["after"]["plan"]["shell"] is True     # the shell plan's own
    assert got["before"] == {"elements": 548} and not got["bigger_machine"]               # never the solid plan's
    assert got["ai_args"] == "{}"                                 # the AI step's decision still rides to the run


def test_a_shell_said_in_words_is_costed_as_the_shell(monkeypatch):
    from meshpipeline.application.geometry_check import MESH_AS_KEY
    _wire(monkeypatch, {MESH_AS_KEY: {"value": "shell", "by": "table", "why": "said"}})
    got = PC.for_reading(SID, SECTION, [{"id": "n1", "text": "3 mm elements", "source": "chat"}])
    assert got is not None and got["after"]["elements"] == 2114 and got["before"] == {"elements": 548}
