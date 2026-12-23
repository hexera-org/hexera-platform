"""CFDREQ-905: the layer stack is told by the wall's area, from one function."""
from __future__ import annotations

from meshpipeline.engines import layer_walls as LW


def test_the_shares_are_by_area_not_by_faces():
    """A body whose fillets are half its faces and 1% of its area: there the stack is cut, elsewhere it is whole."""
    per = {"body": {"faces": 1000, "area_m2": 0.99, "area_without_layers": 0.0, "area_with_full_layers": 1.0, "mean_layers": 5.0},
           "fillets": {"faces": 1000, "area_m2": 0.01, "area_without_layers": 0.5, "area_with_full_layers": 0.0, "mean_layers": 1.0}}
    got = LW.shares(per, 5)
    assert got == {"layer_coverage_pct": 99.2, "layers_mean": 4.96, "layer_area_full_pct": 99.0, "layer_area_any_pct": 99.5}
    assert LW.shares({}, 5) == {} and LW.shares(per, 0) == {}


def test_the_stack_words_do_not_send_the_user_to_another_engine():
    from meshpipeline.pipeline.engine_fallback import deliverable_refusal
    c = deliverable_refusal("layer_stack", {}, {"coverage_pct": 62.0, "layers": 10})
    assert c is not None
    # RESULT-3 (168099657): the one figure the check judges, said with its bar
    assert "62% of the 10 wall layers asked were built; the check needs 80%" in c["words"]
    assert "cfMesh" not in c["way_on"] and "engine" not in c["way_on"]
    assert "fewer layers" not in c["way_on"]
