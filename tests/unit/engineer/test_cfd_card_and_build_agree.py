# Responsibility: Verify that what a CFD build says it carried out is what it built: a wall size and a cell count that
#   ask for different wall cells (the later is built, the earlier is said as not kept), the far field below a body, the
#   total layer height on cfMesh; and that no text the page shows is cut inside a word.
# Boundaries: the routes' own command code on plain plans; nothing is meshed.
from __future__ import annotations

import pytest

from meshpipeline.application.geometry_check import cut_at_word
from meshpipeline.engineer.routes import foam_cfd as F
from meshpipeline.engineer.routes import hexcore as H

SCENE = {"faces": [{"id": "F1", "parts": ["P1"]}], "edges": [], "parts": [{"id": "P1"}]}
SIZE = {"id": "s", "op": "size", "where": ["all"], "size_mm": 4.0}
COUNT = {"id": "n", "op": "count_target", "elements": 2_000_000}


def _rows(controls, monkeypatch, wall_mm=1.75):
    monkeypatch.setattr(H, "_wall_for_count", lambda *a: wall_mm * 1e-3)
    applied: list = []
    plan = H.plan_overrides({"wall_m": 0.008, "min_m": 0.002, "far_m": 0.2, "estimated_cells": 600_000}, controls, SCENE,
                            applied)
    return plan, {r["id"]: r for r in applied}


def test_a_count_after_a_size_is_built_and_the_size_is_said_as_not_kept(monkeypatch):
    plan, rows = _rows([SIZE, COUNT], monkeypatch)
    assert plan["wall_m"] == pytest.approx(0.00175)
    assert rows["n"]["done"] and not rows["s"]["done"] and "1.75 mm" in rows["s"]["note"]


def test_a_size_after_a_count_is_built_and_the_count_is_said_as_not_kept(monkeypatch):
    plan, rows = _rows([COUNT, SIZE], monkeypatch)
    assert plan["wall_m"] == pytest.approx(0.004)
    assert rows["s"]["done"] and not rows["n"]["done"] and "2,000,000" in rows["n"]["note"]


@pytest.mark.parametrize("controls", [[SIZE], [COUNT], [{**SIZE, "size_mm": 1.75}, COUNT]])
def test_settings_that_agree_are_all_carried_out(controls, monkeypatch):
    assert all(r["done"] for r in _rows(controls, monkeypatch)[1].values())


def test_a_face_size_is_not_the_wall_size_the_count_changes(monkeypatch):
    _plan, rows = _rows([{**SIZE, "where": ["F1"]}, COUNT], monkeypatch)
    assert rows["s"]["done"] and rows["n"]["done"]


def test_on_a_ground_the_distance_below_is_said_to_set_nothing():
    plan = {"flow_axis": 0, "body_min": [0, 0, 0], "body_max": [1, 1, 1], "domain_min": [-5, -5, 0],
            "domain_max": [10, 5, 5], "ruler_m": 1.0}
    asked = {"op": "domain", "top": 5, "bottom": 2}
    assert "nothing to set" in H._domain_words({**plan, "ground": {"axis": 2}}, asked)
    assert "same distance above and below" in H._domain_words(plan, asked)


def test_cfmesh_builds_the_total_layer_height():
    route, applied = F.CfMeshCfd.__new__(F.CfMeshCfd), []
    got = route.strategy([{"id": "l", "op": "layers", "where": ["all"], "count": 4, "growth": 1.5, "total_mm": 2.0}],
                         SCENE, {}, applied, [])
    first = got["first_layer_thickness"]
    assert sum(first * 1.5 ** i for i in range(4)) == pytest.approx(2e-3) and "2 mm in all" in applied[0]["note"]


def test_a_shown_note_is_never_cut_inside_a_word():
    words = "The blades sweep. If it is a puller type propeller with the pointed end forward the flow runs the other way"
    for limit in range(20, len(words) + 5):
        got = cut_at_word(words, limit)
        assert len(got) <= limit and set(got.rstrip("\u2026").split()) <= set(words.split()), (limit, got)
    assert cut_at_word(words, 500) == words
