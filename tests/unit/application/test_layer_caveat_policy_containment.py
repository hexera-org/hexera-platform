# The snappy layer-coverage criterion is advisory only: its threshold stays 0.0 and it never gates.
from meshpipeline.engines.snappy.criteria import CRITERIA_ROWS


def test_the_advisory_layer_threshold_is_still_zero():
    row = next(c for c in CRITERIA_ROWS if c.key == "layer_coverage_pct")
    assert row.threshold == 0.0 and row.gating is False

