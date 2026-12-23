# Responsibility: Verify the pipeline deadline's own arithmetic: absolute, finite, and never moved by reading it.
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application import pipeline_budget as pb


def test_setting_is_finite_and_positive():
    assert isinstance(rtcfg.PIPELINE_TOTAL_TIMEOUT_SECONDS, int)
    assert rtcfg.PIPELINE_TOTAL_TIMEOUT_SECONDS > 0


def test_deadline_is_absolute_from_created_at():
    created = datetime(2030, 1, 1, tzinfo=UTC)
    dl = pb.deadline_epoch_from_created_at(created)
    assert dl == created.timestamp() + rtcfg.PIPELINE_TOTAL_TIMEOUT_SECONDS


def test_deadline_does_not_move_with_repeated_computation():
    created = datetime.now(UTC) - timedelta(hours=1)
    assert pb.deadline_epoch_from_created_at(created) == pb.deadline_epoch_from_created_at(created)


def test_exhausted_when_created_far_in_the_past():
    old = datetime.now(UTC) - timedelta(seconds=rtcfg.PIPELINE_TOTAL_TIMEOUT_SECONDS + 100)
    assert pb.is_exhausted(pb.deadline_epoch_from_created_at(old))


def test_not_exhausted_for_a_fresh_job():
    assert not pb.is_exhausted(pb.deadline_epoch_from_created_at(datetime.now(UTC)))


def test_remaining_seconds():
    dl = time.time() + 100
    assert 95 < pb.remaining_seconds(dl) <= 100


# the state field is registered
def test_pipeline_deadline_epoch_is_a_registered_state_field():
    from meshpipeline.contracts.pipeline_state import PipelineState
    from meshpipeline.pipeline import data_contract as dc
    assert "pipeline_deadline_epoch" in PipelineState.__annotations__
    assert "pipeline_deadline_epoch" in dc.STATE_FIELDS
