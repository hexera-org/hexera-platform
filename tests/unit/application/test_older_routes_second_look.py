# Responsibility: Pin wave 7 F item 7: the older second look's per-mark result lines (engines/marked_spots.result_lines,
#   reached from application/pipeline_run._notes_remarks) are never written on a run Opus owns. A kept part's
#   send-back of an older run whose kind is Opus's (a 3D flow, an FEA solid) is dispatched as a rebuild with the
#   dispute on the parent's payload, and the run's start records it as Opus's (opus_run.owner_of reads the kind) - so
#   the path is reachable on Opus's run. A send-back comes after a delivery: the stage before the plan step does not
#   apply here.
# Boundaries: pure over run states; no API, no workspace, no model.
from __future__ import annotations

from meshpipeline.application import pipeline_run as PR
from meshpipeline.engines.marked_spots import LEAD
from meshpipeline.pipeline import opus_run

DISPUTE = {"of_job_id": "0f0f0f0f-1111-4222-8333-444455556666", "mode": "rebuild", "comment": "",
           "flags": [{"x": 0.0, "y": 0.0, "z": 0.0}],
           "marks": [{"ordinal": 1, "faces": [{"id": "Face_2", "label": "Face 2 · flat", "sig": {"a": 1}}]}]}
FINDINGS = [{"ordinal": 1, "status": "not_confirmed", "observation": "elements look even", "explanation": "",
             "measurements": "aspect ratio max 3.2"}]


def _rebuild(parent_payload: dict) -> dict:
    # api/v1/simulation._second_look: the parent's own payload with the dispute added; the run's start records its owner
    run = {**parent_payload, "user_dispute": DISPUTE, "dispute_flag_findings": FINDINGS}
    return {**run, opus_run.RUN_OWNER: opus_run.owner_of(run)}


def test_a_rebuild_of_a_3d_flow_run_starts_as_opus_and_gets_no_older_mark_lines():
    run = _rebuild({"purpose": "external_cfd", "dimensionality": "3D"})
    assert run[opus_run.RUN_OWNER] == opus_run.OWNER_OPUS          # reachable: the rebuild is Opus's run
    assert not [s for s in PR._notes_remarks(run) if str(s).startswith(LEAD)]


def test_a_rebuild_on_a_kept_route_keeps_its_mark_lines():
    run = _rebuild({"purpose": "conjugate_heat_transfer", "dimensionality": "3D"})
    assert run[opus_run.RUN_OWNER] == opus_run.OWNER_KEPT
    lines = [s for s in PR._notes_remarks(run) if str(s).startswith(LEAD)]
    assert len(lines) == 1 and "nothing was made finer there" in lines[0]
