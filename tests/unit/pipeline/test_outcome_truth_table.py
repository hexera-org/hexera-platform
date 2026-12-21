# Responsibility: Verify verdict normalisation and quality classification across their full truth table.
from __future__ import annotations

import pytest

from meshpipeline.pipeline.outcome import classify_quality, normalize_verdict


@pytest.mark.parametrize(
    "raw, expected",
    [
        # the EXACT wire forms the current Reviewer writes, plus surrounding whitespace
        ("PASS", "PASS"),
        ("FAIL", "FAIL"),
        ("  PASS  ", "PASS"),
        ("  FAIL  ", "FAIL"),
        # everything else is "no verdict" - the boundary parser is deliberately not permissive
        ("pass", ""),
        ("fail", ""),
        ("passed", ""),
        ("<<PASS>>", ""),          # an api_failure MARKER form, never a verdict
        ("<<FAIL>>", ""),
        ("", ""),
        ("nonsense", ""),
        (None, ""),
    ],
)
def test_normalize_verdict(raw, expected):
    assert normalize_verdict(raw) == expected



# VER-5: the measured limits decide - the review's verdict is a note and no longer part of the outcome
_TRUTH_TABLE = [
    ("",  False, True,  "succeeded"),
    ("x", False, True,  "api_failure"),
    ("x", True,  True,  "api_failure"),
    ("",  True,  True,  "unsolvable"),
    ("x", True,  False, "api_failure"),
    ("",  True,  False, "unsolvable"),
    ("",  False, False, "pipeline_failure"),
]


@pytest.mark.parametrize(
    "api_failure, solvability_failed, executor_ever_succeeded, expected",
    _TRUTH_TABLE,
)
def test_classify_quality_truth_table(api_failure, solvability_failed, executor_ever_succeeded, expected):
    actual = classify_quality(
        api_failure=api_failure,
        solvability_failed=solvability_failed,
        executor_ever_succeeded=executor_ever_succeeded,
    )
    assert actual == expected
