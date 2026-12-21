# Responsibility: Verify each criterion carries a rationale and evidence link, and gates in its declared order.
from meshpipeline.engines.quality_criteria import (  # noqa: E402
    criteria_for,
    evaluate,
    render_defaults_block,
    render_report,
)
from meshpipeline.engines.registry import engine_names  # noqa: E402


def production_grade(engine: str, measurements: dict) -> tuple[bool, dict | None]:
    # the gate as engines/manifest reads the rows (the first failing gating row, in declared order); the shipped twin
    # had no caller and went in wave 9 (contracts D8)
    failing = next((r for r in evaluate(engine, measurements) if r["gating"] and r["passed"] is False), None)
    return failing is None, failing


_CLEAN_SNAPPY = {"timed_out": False, "rc": 0, "wall_faces": 227461,
                 "fatal": [], "skew_fraction": 3e-6}


def test_every_criterion_has_rationale_and_https_evidence():
    # rows now load through the SPEC (EngineSpec.criteria) - no pipeline-level dict
    for engine in engine_names():
        criteria = criteria_for(engine)
        assert criteria, f"{engine} has no criteria"
        for c in criteria:
            assert len(c.rationale) > 40, f"{engine}/{c.key}: rationale too thin to justify anything"
            assert c.evidence_url.startswith("https://"), f"{engine}/{c.key}: no https citation"


def test_historical_thresholds_are_preserved():
    snappy = {c.key: c for c in criteria_for("snappy")}
    assert snappy["skew_fraction"].threshold == 5e-4 and snappy["skew_fraction"].op == "<="
    assert snappy["rc"].threshold == 0 and snappy["rc"].gating
    assert snappy["wall_faces"].op == ">" and snappy["wall_faces"].threshold == 0
    assert snappy["fatal"].op == "empty" and snappy["fatal"].gating
    # (VER-new2: the advisory row reads the verdict's own 70, not snappyHexMesh's maxNonOrtho 65)
    assert snappy["max_non_ortho"].threshold == 70.0 and not snappy["max_non_ortho"].gating
    cf = {c.key: c for c in criteria_for("cfmesh")}
    assert "fatal" in cf and "rc" in cf
    assert "skew_fraction" not in cf     # localization bar is snappy's (hex+prism) bar
    assert "wall_faces" not in cf


def test_unknown_engine_falls_back_to_the_catalog_default():
    from meshpipeline.engines.registry import default_engine
    assert criteria_for("does-not-exist") == criteria_for(default_engine())


def test_production_grade_clean_mesh_passes():
    ok, failing = production_grade("snappy", _CLEAN_SNAPPY)
    assert ok and failing is None


def test_production_grade_fails_on_first_gating_violation_in_order():
    ok, failing = production_grade("snappy", {**_CLEAN_SNAPPY, "timed_out": True, "rc": 1})
    assert not ok and failing["key"] == "timed_out"   # ordered: timeout precedes rc
    ok, failing = production_grade("snappy", {**_CLEAN_SNAPPY, "fatal": ["open cells"]})
    assert not ok and failing["key"] == "fatal"
    # the share of skewed faces is a production limit (VER-2), not a validity bar (LAD-cfd-3)
    ok, failing = production_grade("snappy", {**_CLEAN_SNAPPY, "skew_fraction": 1e-3})
    assert ok and failing is None


def test_missing_measurement_is_not_evaluated_and_does_not_fail():
    rows = {r["key"]: r for r in evaluate("snappy", {"fatal": []})}
    assert rows["fatal"]["passed"] is True
    assert rows["skew_fraction"]["passed"] is None    # absent → not evaluated
    ok, _ = production_grade("snappy", {"fatal": []})
    assert ok                                          # absent gating keys don't fail


def test_advisory_criteria_never_gate():
    ok, _ = production_grade("snappy", {**_CLEAN_SNAPPY,
                                        "max_non_ortho": 89.0, "layer_coverage": 0.0})
    assert ok


def test_render_report_carries_measured_values_and_links():
    report = render_report(evaluate("snappy", _CLEAN_SNAPPY))
    assert "PASS" in report and "https://" in report
    assert "227461" in report


def test_render_defaults_block_covers_both_engines_with_links():
    block = render_defaults_block()
    assert "[snapped cube mesh]" in block and "[even-layer cube mesh]" in block
    assert block.count("https://") >= 8


# --- judge parity: same verdicts + repair guidance as the pre-registry chain --- #


