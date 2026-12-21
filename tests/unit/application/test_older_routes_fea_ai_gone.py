# Responsibility: Verify R3 of the clean-out: the FEA_AI flag is gone with the rules reading it switched in, so the user's notes are read by the model (never by rules because a flag says off) - at the "Your model" panel before the plan step, at the run's start, on a change, and for the card's cost - and the FEA lab switches FEA_MMG, FEA_SHAPE_MEND and FEA_SHORT_ALONG are gone too.
# Boundaries: the readers' wiring only; the model reader is a stand-in.
# Collaborates with: application/model_spec.py, application/change_spec.py, application/part_matches.py, engines/fea_ai.py, settings/inventory.py.
"""R3 (clean-out, 20 Dec): no flag hands a part's words to the rules."""
from __future__ import annotations

import inspect

import pytest

GONE = ("FEA_AI", "FEA_MMG", "FEA_SHAPE_MEND", "FEA_SHORT_ALONG")


def test_the_flags_are_gone_from_the_settings_and_the_code():
    from meshpipeline.engines import fea_ai, fea_mmg
    from meshpipeline.settings import inventory
    src = inspect.getsource(inventory)
    for name in GONE:
        assert f'EnvVar("{name}"' not in src, name
    assert not hasattr(fea_ai, "FEA_AI") and not hasattr(fea_mmg, "ENABLED")


def test_the_panel_reads_the_words_with_the_model_even_with_the_old_switch_set(monkeypatch):
    """Before the plan step: the "Your model" panel's reading (model_spec._read_into, read_now's) never asks the
    reader for its rules reading - FEA_AI=off in the environment changes nothing."""
    monkeypatch.setenv("FEA_AI", "off")
    from meshpipeline.agents.intake import model_spec_reader as R
    from meshpipeline.application import model_spec as SPEC
    seen: list[dict] = []

    def read_sync(words, facts, **kw):
        seen.append(kw)
        return {"by": "model", "bodies": {}, "brief": []}
    monkeypatch.setattr(R, "read_sync", read_sync)
    monkeypatch.setattr(SPEC, "save", lambda sid, record: None)
    SPEC._read_into("s-panel", {}, [{"text": "fixed at the bolt holes, 2 kN on the top face"}],
                    {"bodies": [{"id": "Part_1"}]}, "k1", route=SPEC.ROUTE_FEA, owner_id="u1")
    assert seen and seen[0].get("use_model", True) is True
    for fn in (SPEC.read_now, SPEC.read_for_run, SPEC._read_into):
        assert "use_model" not in inspect.signature(fn).parameters


def test_a_change_s_words_are_read_by_the_model(monkeypatch):
    monkeypatch.setenv("FEA_AI", "off")
    from meshpipeline.application import change_spec as CS
    from meshpipeline.application import model_spec as SPEC
    seen: list[dict] = []
    monkeypatch.setattr(SPEC, "load", lambda sid: {})
    monkeypatch.setattr(SPEC, "_facts", lambda sid: {"bodies": [{"id": "Part_1"}]})
    monkeypatch.setattr(CS, "read_sync", lambda notes, facts, **kw: seen.append(kw) or {})
    notes = [{"text": "make it finer at the fillet", "change_of": "job-1"}]
    CS.at_run_start("s-change", notes, job_id="job-2", owner_id="u1", route=SPEC.ROUTE_FEA)
    assert seen and "use_model" not in seen[0]
    assert "use_model" not in inspect.signature(CS.at_run_start).parameters


@pytest.mark.parametrize("route", ["fea", "cfd"])
def test_the_card_s_notes_reading_asks_the_model(monkeypatch, route):
    monkeypatch.setenv("FEA_AI", "off")
    from meshpipeline.application import part_matches as PM
    # (no switch left: the route's ask is its consumer and purpose only, and the model is asked on every route)
    assert len(PM._route_ask(PM.ROUTE_CFD if route == "cfd" else PM.ROUTE_FEA)) == 2


def test_the_fea_ai_step_has_no_switch_left():
    """engines/fea_ai.decide has no switch of its own left, not even an enabled= argument (wave 2 I: none in the
    product ever passed one)."""
    from meshpipeline.engines import fea_ai as FA
    assert "enabled" not in inspect.signature(FA.decide).parameters
