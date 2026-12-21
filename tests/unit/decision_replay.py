# Responsibility: Replay a run's why record in the tests: every entry whose stage has a pure rule function is decided
#   again from its recorded inputs, and a disagreement is said in words. The proof the rulebook describes the code
#   (contracts/decision_record "THE REPLAY"); no shipped code replays a record, so it lives with the tests.
# Boundaries: pure over plain data; reads the rule functions of contracts/decision_record and contracts/work_limits, and holds the guard replay (work_limit, TIME-2) no shipped code calls.
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from meshpipeline.contracts import decision_record as dr
from meshpipeline.contracts import work_limits as wl


def work_limit(inputs: Mapping[str, Any]) -> tuple[int, str]:
    """The guard a step was given, decided again from its recorded planned work (the why record's `work_limit` entry):
    (guard seconds, TIME-2). Nothing here reads the clock, so the same plan gives the same guard on any machine."""
    try:
        work = wl.PlannedWork(where=str(inputs.get("where") or ""), unit=str(inputs.get("unit") or ""),
                              amount=wl._num(inputs.get("amount")), rate=wl._num(inputs.get("rate")),
                              floor_s=float(inputs.get("floor_s") or 1.0),
                              ceiling_s=float(inputs.get("ceiling_s") or 1.0),
                              steps=float(inputs.get("steps") or 1.0))
    except (TypeError, ValueError):
        return 0, ""
    return work.guard_seconds, wl.TIME_GUARD


#: stage -> the pure rule function that decides it again from the recorded inputs
REPLAYERS: dict[str, Callable[[Mapping[str, Any]], tuple[Any, str]]] = {
    dr.STAGE_ENGINE_PICK: dr.engine_pick,
    dr.STAGE_SWITCH: dr.switch,
    dr.STAGE_DELIVERED: dr.delivered,
    dr.STAGE_VERDICT: dr.verdict,
    dr.STAGE_WORK_LIMIT: work_limit,         # the guard seconds from a step's planned work (TIME-2)
    dr.STAGE_GUARD: wl.after_trip,           # what the run did after a guard trip (TIME-3)
}


def replay(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """Every entry decided again from its recorded inputs. Returns the disagreements, in words ([] when the record
    agrees with its rules). An entry whose stage has no rule function here is a decision cited by its own code
    (`dr.cite`), and is checked by that code's own tests."""
    out: list[str] = []
    for i, e in enumerate(entries):
        fn = REPLAYERS.get(str(e.get("stage") or ""))
        if fn is None:
            continue
        value, rule = fn(e.get("inputs") or {})
        if rule != e.get("rule") or value != e.get("value"):
            out.append(f"entry {i} ({e.get('stage')}): recorded {e.get('value')!r} by "
                       f"{e.get('rule')}, the rule gives {value!r} by {rule}")
    return out


__all__ = ["REPLAYERS", "replay", "work_limit"]
