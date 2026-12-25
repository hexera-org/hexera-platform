# Responsibility: Say which claim a run was begun under, for everything that names its steps.
# Boundaries: one number per job, in this process; who may write is the fence's (application/execution_fence).
"""A run that goes on after its worker was lost keeps the number it was begun under (application/run_goes_on): a step that was
said and shown before is the same step, not a second one."""
from __future__ import annotations

_BEGAN: dict[str, int] = {}


def begun(job_id: object, generation: int) -> None:
    """This job's run was begun under `generation`; 0: under the claim that runs it now."""
    if generation:
        _BEGAN[str(job_id)] = int(generation)
    else:
        _BEGAN.pop(str(job_id), None)


def begun_under(job_id: object) -> int:
    return _BEGAN.get(str(job_id), 0)


__all__ = ["begun", "begun_under"]
