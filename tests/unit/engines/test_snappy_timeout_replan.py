# Responsibility: Verify a mesh run that ran out of time is reported as a timeout, and that a snappy pass its guard clock stops is a guard trip - never a coarser re-plan.
# Boundaries: the Cloud Run exchange's deadline, the snappy judge, the planner's coarsening and both snappy drivers' pass loops; the native toolchain is stubbed at the engine seam.
"""Job 470c3eb9 (shell-and-tube exchanger, internal snappy): pass 1 dispatched snappyHexMesh to
Cloud Run and no result came back in 50 minutes. The worker reported exit -3, "INFRASTRUCTURE
failure - the mesh run never started", the judge told the planner to resubmit the plan
unchanged, and pass 2 rebuilt the identical case for another 50 minutes. A dispatched run that
does not come back in time is a TIMEOUT, and it says so plainly.

Since D3 (docs/RULES.md TIME-1..3) a pass that runs past its guard is not re-planned coarser: the
guard is set from the pass's planned cells, a pass it stops ends the passes as a guard trip, and
the attempt is replayed as an infrastructure failure - so how coarse a mesh comes out never
depends on how busy the machine was. A pass that came out BROKEN (measured) is still followed by a
coarser one, and never rebuilt byte for byte."""
from __future__ import annotations

import types

import pytest

from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE, RC_TIMED_OUT

OP = "projects/p/locations/us-central1/operations/op-470c3eb9"


# the exchange: a dispatched run that never returns ran out of time

@pytest.fixture
def dispatched(monkeypatch):
    from meshpipeline.adapters.mesh_execution import cloud_run_client as crc
    for k, v in {"GCP_PROJECT_ID": "proj", "GCP_MESH_BUCKET": "bkt", "CLOUDRUN_JOB": "job",
                 "GCP_REGION": "us-central1"}.items():
        monkeypatch.setattr(crc.provcfg, k, v)

    class _Blob:
        def upload_from_string(self, *_a, **_k):
            return None

        def exists(self):
            return False

    class _Client:
        def bucket(self, _name):
            return types.SimpleNamespace(blob=lambda *_a, **_k: _Blob())

    monkeypatch.setattr("meshpipeline.adapters.mesh_execution.gcs_exchange.storage_client",
                        lambda: _Client())
    triggered: list = []

    def _trigger(**kw):
        triggered.append(kw)
        return crc.CloudRunOperationReference(OP)

    monkeypatch.setattr(crc, "_trigger_job", _trigger)
    # the result document never appears before the deadline (the remote ran 50m47s)
    monkeypatch.setattr(crc, "_poll_gcs_json", lambda *_a, **_k: None)
    return types.SimpleNamespace(crc=crc, triggered=triggered)


def test_a_dispatched_run_with_no_result_by_the_deadline_is_a_timeout(dispatched, tmp_path):
    r = dispatched.crc.run_mesh_remote(tmp_path, engine="snappy", timeout=2400,
                                       operation_key="a" * 64)
    assert dispatched.triggered, "the run was dispatched"
    assert r["timed_out"] is True
    assert r["rc"] == RC_TIMED_OUT and r["rc"] != RC_INFRASTRUCTURE
    assert "ran out of time" in r["log_tail"] and "50 min" in r["log_tail"]
    assert "never started" not in r["log_tail"]
    # the accepted operation travels back, so the claim records the run as accepted and a
    # replacement worker collects its late result rather than starting another
    assert r["provider_reference"] == OP


# the planner's coarsening

_TIMED_OUT = {"approach": "Balanced internal snappyHexMesh, level-3 wall", "cells_across_diameter": 40,
              "surface_level": 3, "feature_level": 4, "n_layers": 5, "max_cells": 8_000_000}


# the drivers, end to end, with the native toolchain stubbed at the engine seam


# A STUCK run: since no time limit is guessed any more (contracts/native_time), a snappy run comes
# back timed out only when it made no progress for the stall window (`stalled`) or met even a VM's
# wall - and those alone pull the re-plan-smaller lever these tests pin. A run stopped at the Cloud
# Run wall still working moves to a VM instead (test_snappy_progress_not_clock.py).
_TIMEOUT = {"rc": RC_TIMED_OUT, "timed_out": True, "stalled": True, "provider_reference": OP,
            "log_tail": "snappy: snappyHexMesh made no progress for 15 minutes."}
_CLEAN = {"cells": 1_500_000, "fatal": [], "skew_fraction": 0.0, "skew_faces": 0}


_BRAKED = {"rc": -1, "timed_out": False, "oversize": {"stage": "castellated", "cells": 4_967_384,
                                                      "budget": 2_000_000, "margin": 1.5, "ratio": 2.48}}


