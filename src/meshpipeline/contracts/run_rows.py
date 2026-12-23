# Responsibility: THE RUN BOX'S FIVE STEPS ON THE SERVER: which step a run is in now, since when, and what the page's live line
#   says of it - read from the run's own event log by the page's own rule, so Opus and the page name the same step.
# Owns: the steps' names, which backend stage feeds which step, and the fold of a run's log into the step it is in (step_of).
# Boundaries: pure. The page's table is apps/console/public/static/js/core/run_rows.js and its rule render/stage.js (node,
#   _activate, attempt); tests/unit/contracts/test_run_rows.py holds the two tables equal. A step nothing said is not guessed.
# Collaborates with: events (the vocabulary), contracts/narration.STAGES (the mesher's steps in the user's words),
#   application/run_state.py (what Opus is told of a run).
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

#: the steps in the order a run goes through them: (key, the title the page shows)
ROWS = (("repair", "Checking your CAD"), ("engine", "Choosing the engine"), ("design", "Designing the mesh"),
        ("build", "Creating the mesh"), ("review", "Reviewing the mesh"))
#: which step each backend stage feeds
STAGE_ROW = {"intake": "repair", "repair": "repair", "geometry_admission": "repair", "engine_select": "engine",
             "builder": "build", "executor": "review", "classifier": "review", "reviewer": "review", "outcome": "review"}
#: the builder designs, then builds: what it says before its mesher starts is the design
DESIGNS_IN = "builder"
#: the step the product's checks, the review and the packing are
REVIEW = "review"
_ORDER = [k for k, _ in ROWS]
_TITLE = dict(ROWS)
#: the narration kinds that are no live line: a chat line, and the mark that a mesh is ready
_NOT_LIVE = ("say", "ready")


def _starts_build(e: Mapping[str, Any]) -> bool:
    return e.get("type") == "meshing" or (e.get("type") == "narrate" and e.get("kind") == "machine")


def _parsed(events: Iterable[Any]) -> list[Mapping[str, Any]]:
    out = []
    for r in events or []:
        try:
            e = json.loads(r) if isinstance(r, str | bytes) else r
        except (TypeError, ValueError):
            continue
        if isinstance(e, Mapping) and e.get("type") and e.get("ts"):
            out.append(e)
    return out


def _live_line(e: Mapping[str, Any]) -> str:
    """What the page's live line says of this event; "" for one that is no live line."""
    from meshpipeline.contracts.narration import STAGES, UNKNOWN_STAGE
    kind = e.get("type")
    if kind == "narrate" and e.get("kind") not in _NOT_LIVE:
        return str(e.get("text") or "")
    if kind == "mesh_stage":
        return STAGES.get(str(e.get("key") or ""), UNKNOWN_STAGE)[1]
    if kind == "repair_progress":
        got = e.get("progress")
        return str(got.get("text") or "") if isinstance(got, Mapping) else ""
    return ""


def step_of(events: Iterable[Any]) -> dict[str, Any]:
    """The step a run is in by its log: {key, name, since (the event's own time), doing (the page's live line), attempt,
    begun_again_at, sent_back (the checks the last attempt did not pass), waits (said while it moves to another machine
    and nothing runs)}, each only when the log says it. {} for a run that has said nothing. A new attempt, and a run
    picked up by another machine, start the later steps again; nothing else goes back."""
    now, since, doing, lane, waits = "", "", "", "", ""
    building = asked = named = opened = False
    attempt: int | None = None
    again_at = ""
    failed: list[str] = []
    sent_back: list[str] = []

    def to(key: str, at: str) -> None:
        nonlocal now, since, doing
        if key != now and (not now or _ORDER.index(key) > _ORDER.index(now)):
            now, since, doing = key, at, ""

    for e in _parsed(events):
        typ, at = str(e["type"]), str(e["ts"])
        said_by = str(e.get("stage") or "")
        if typ == "closing":
            continue
        if typ == "attempt":
            n = e.get("n")
            if isinstance(n, int) and not isinstance(n, bool):
                before = attempt if attempt is not None else (1 if building else None)
                if before is not None and n > before:
                    now = since = doing = ""
                    building, sent_back, failed = False, failed, []
                    again_at = at
                attempt = n
            lane, waits = said_by or lane, ""
            if now == "repair" and asked and not named:
                to("engine", at)
            continue
        if typ == "note" and not said_by:
            # (a line of no stage is the maintenance's, said when a run moves to another machine: it starts over there)
            now = since = doing = lane = ""
            building, again_at, failed, waits = False, at, [], str(e.get("text") or "")
            continue
        lane, waits = said_by or lane, ""
        if typ == "check" and e.get("ok") is False:
            failed.append(str(e.get("detail") or e.get("statement") or ""))
        row = STAGE_ROW.get(lane) or now or "engine"
        if lane == DESIGNS_IN:
            opened = True
            building = building or _starts_build(e)
            named = named or typ == "meshing"
            row = "design" if typ == "receipt" or not building else "build"
        if row == "engine":
            asked = asked or not building
            named = named or typ == "note"
            if now in ("", "repair"):
                # (the CAD check comes first: an engine named before it is over is kept until its turn)
                row = "repair"
            elif now == "engine" and named and opened:
                row = "design"
        elif row == "design" and asked and not named:
            row = "engine"
        to(row, at)
        if (line := _live_line(e)) and row == now:
            doing = line
    out = {"key": now, "name": _TITLE.get(now, ""), "since": since, "doing": doing, "attempt": attempt,
           "begun_again_at": again_at, "waits": waits, "sent_back": [x for x in dict.fromkeys(sent_back) if x]}
    return {k: v for k, v in out.items() if v not in ("", None, [])}


__all__ = ["DESIGNS_IN", "REVIEW", "ROWS", "STAGE_ROW", "step_of"]
