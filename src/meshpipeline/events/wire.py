# Responsibility: Say what a public event is on the wire: the closed type set and the wire's shape.
# Owns: the event types, `wire_of` (`type`, `stage`, `ts`, then the event's own fields) and the closing event's data.
# Boundaries: plain data in and out: no clock (the caller gives `ts`), no transport.
from __future__ import annotations

from typing import Any, Final

__all__ = ["is_event_type", "wire_of", "closing_data", "closing_wire"]

# the closed set of event types
STAGE:      Final = "stage"       # a stage became active
ATTEMPT:    Final = "attempt"     # a rebuild opened attempt N of M
NOTE:       Final = "note"        # a line written by a human, for a human
CHECK:      Final = "check"       # a validation result + what it proves
ACTION:     Final = "action"      # an agent took a step, in plain words (nothing writes it now: kept so stored logs replay)
SEARCH:     Final = "search"      # an agent looked something up
SCREENSHOT: Final = "screenshot"  # the reviewer's view of the mesh
FILE:       Final = "file"        # a file the run produced, by name and size only
REASONING:  Final = "reasoning"   # an agent thought: ACTIVITY in safe mode, content in raw
RATIONALE:  Final = "rationale"   # the APPLICATION's own conclusion, both modes
TOOL_CALL:  Final = "tool_call"   # a tool was invoked
TOOL_RESULT: Final = "tool_result"  # …and what came back
MESHING:    Final = "meshing"     # the mesher started, with the engine's declared budget
MESHED:     Final = "meshed"      # the mesher finished, with the cell count
PLAN:       Final = "plan"        # the mesh the run would build (nothing writes it now: kept so stored logs replay)
MESH_STAGE: Final = "mesh_stage"  # what the running mesher is doing now, as it reports it
NARRATE:    Final = "narrate"     # a step row or a commentary line, in plain words (contracts/narration)
REPAIR_PROGRESS: Final = "repair_progress"  # where the CAD repair is, in plain words (pipeline/repair_progress)
RECEIPT:   Final = "receipt"     # what a stage did, as rows of measured fact - including what it refused
VERDICT:    Final = "verdict"     # the reviewer's decision
CLOSING:    Final = "closing"     # the run's final word to the user

EVENT_TYPES: Final[frozenset[str]] = frozenset({
    STAGE, ATTEMPT, NOTE, CHECK, ACTION, SEARCH, FILE,
    SCREENSHOT, MESHING, MESHED, VERDICT, CLOSING,
    REASONING, RATIONALE, TOOL_CALL, TOOL_RESULT, PLAN, MESH_STAGE, NARRATE, RECEIPT,
    REPAIR_PROGRESS,
})


def is_event_type(kind: Any) -> bool:
    """`kind in EVENT_TYPES`: whether a payload's type is one the browser may receive."""
    return kind in EVENT_TYPES


def wire_of(type_: Any, stage: Any, data: Any, ts: Any) -> dict[str, Any]:
    """An event as the browser receives it: its type, stage and time, then its own fields."""
    return {"type": type_, "stage": stage, "ts": ts, **data}


def closing_data(text: Any, event_id: Any = "") -> dict[str, Any]:
    data: dict[str, Any] = {"text": str(text)}
    if event_id:
        data["event_id"] = str(event_id)
    return data


def closing_wire(text: Any, event_id: Any, ts: Any) -> dict[str, Any]:
    """`closing(text, event_id).wire()`, at the time given."""
    return wire_of(CLOSING, "", closing_data(text, event_id), ts)
