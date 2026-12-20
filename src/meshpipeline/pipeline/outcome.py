# Responsibility: Classify a run's measured outcome into the corpus vocabulary.
# Boundaries: a narrow mapping, kept separate so the corpus export reads one rule. The measured limits decide (VER-5):
#   a mesh every gate passed is the run's success, whatever a review said of it - the review only adds notes.
from __future__ import annotations

from meshpipeline.contracts.review_outcome import normalize_verdict
from meshpipeline.pipeline.enums import QualityOutcome

__all__ = ["normalize_verdict", "classify_quality"]


def classify_quality(
    *,
    api_failure: str = "",
    solvability_failed: bool = False,
    executor_ever_succeeded: bool = False,
) -> str:
    if api_failure:
        return QualityOutcome.API_FAILURE
    if solvability_failed:
        return QualityOutcome.UNSOLVABLE
    if not executor_ever_succeeded:
        return QualityOutcome.PIPELINE_FAILURE
    return QualityOutcome.SUCCEEDED
