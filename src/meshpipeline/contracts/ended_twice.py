# Responsibility: The step of a run that ended the program it ran in twice: its name, and that it is not run a third time.
# Owns: the steps' names in plain words, which step of which job it is in this process, and what is raised where nothing is left to give.
# Boundaries: no counting (application/run_goes_on) and no step's own answer (pipeline/ended_twice).
# Collaborates with: application/pipeline_run.py (says which step), pipeline/graph.py (asks before each one).
"""THE SAME DEATH AT THE SAME STEP TWICE IS NOT A LOST MACHINE. A run that got further since is taken up as often as it takes;
one whose program ended twice in a step, with nothing finished between the two, does not run that step again."""
from __future__ import annotations

from meshpipeline.errors import FailureClass, SystemFailure

#: each step of a run as a person reads it; "" is what comes after the last one
STEPS = {
    "node_intake": "reading the request",
    "node_engine_select": "choosing the mesher",
    "node_repair_inspect": "looking for what to repair in the CAD",
    "node_repair_attempt": "the CAD repair",
    "node_repair_handback": "the CAD repair",
    "node_repair_deliver": "handing over the repaired CAD",
    "node_geometry_admission": "the check of the part",
    "node_builder": "getting the build ready",
    "node_executor": "the last check of the finished mesh",
    "node_reviewer": "the review of the finished mesh",
    "": "handing over the result",
}
SAID = "The program ended twice in the same step ({step}), so it is not run a third time."

#: in the record of a step that was left out for it
KEY = "ended_twice"

_NOT_AGAIN: dict[str, str] = {}


class StepEndedTwice(SystemFailure):
    """Two workers ended in `node`, and there is nothing to go on with but that step."""

    def __init__(self, node: str) -> None:
        self.node = str(node)
        super().__init__("pipeline", FailureClass.ENDED_TWICE, f"two workers ended in the same step: {step_words(node)}")

    def __reduce__(self):
        return (type(self), (self.node,))


def step_words(node: str) -> str:
    return STEPS.get(str(node), "a step after the mesh was built")


def said(node: str) -> str:
    return SAID.format(step=step_words(node))


def not_again(job_id: object, node: str) -> None:
    """`node` ended two workers of this job in a row: it is not run a third time in this process."""
    _NOT_AGAIN[str(job_id)] = str(node)


def asked(job_id: object, node: str) -> bool:
    """Whether `node` is that step, asked as it begins: said once, since what it is run for later is another try."""
    if _NOT_AGAIN.get(str(job_id)) != str(node):
        return False
    del _NOT_AGAIN[str(job_id)]
    return True


__all__ = ["KEY", "SAID", "STEPS", "StepEndedTwice", "asked", "not_again", "said", "step_words"]
